from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import sqlite3
import struct
import time
from datetime import datetime
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_DATA_DIR = BASE_DIR / "data"
DEFAULT_DATA_DIR.mkdir(parents=True, exist_ok=True)


def env_first(*keys: str, default: str = "") -> str:
    for key in keys:
        value = os.getenv(key)
        if value is not None and str(value).strip() != "":
            return str(value).strip()
    return default


DATA_DIR = Path(env_first("WECOM_DATA_DIR", default=str(DEFAULT_DATA_DIR))).resolve()
DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = Path(env_first("WECOM_DB_PATH", default=str(DATA_DIR / "messages.db"))).resolve()
JSONL_PATH = Path(env_first("WECOM_JSONL_PATH", default=str(DATA_DIR / "messages.jsonl"))).resolve()
ORDER_PARSER_CMD = env_first("ORDER_PIPELINE_CMD", "ORDER_PARSER_CMD")
WECHATWORK_TOKEN = env_first("WECOM_TOKEN", "WECHATWORK_TOKEN")
WECHATWORK_ENCODING_AES_KEY = env_first("WECOM_ENCODING_AES_KEY", "WECHATWORK_ENCODING_AES_KEY")
WECHATWORK_RECEIVE_ID = env_first("WECOM_CORP_ID", "WECHATWORK_RECEIVE_ID")
APP_NAME = env_first("APP_NAME", default="wecom-relay-poc")

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger(APP_NAME)

app = FastAPI(title="WeCom Relay POC", version="0.1.0")


def ensure_db() -> None:
    conn = sqlite3.connect(DB_PATH)
    try:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS inbound_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                received_at TEXT NOT NULL,
                source TEXT NOT NULL,
                msg_type TEXT,
                from_user TEXT,
                to_user TEXT,
                create_time TEXT,
                content TEXT,
                msg_id TEXT,
                raw_xml TEXT NOT NULL,
                raw_payload TEXT NOT NULL
            )
            """
        )
        conn.commit()
    finally:
        conn.close()


def pkcs7_unpad(data: bytes) -> bytes:
    if not data:
        raise ValueError("empty plaintext")
    pad = data[-1]
    if pad < 1 or pad > 32:
        raise ValueError("invalid PKCS7 padding")
    if data[-pad:] != bytes([pad]) * pad:
        raise ValueError("bad PKCS7 padding bytes")
    return data[:-pad]


def decrypt_wecom(encrypted_b64: str, encoding_aes_key: str) -> tuple[str, str]:
    key = base64.b64decode(encoding_aes_key + "=")
    cipher = Cipher(algorithms.AES(key), modes.CBC(key[:16]))
    decryptor = cipher.decryptor()
    encrypted = base64.b64decode(encrypted_b64)
    plaintext = decryptor.update(encrypted) + decryptor.finalize()
    plaintext = pkcs7_unpad(plaintext)

    if len(plaintext) < 20:
        raise ValueError("decrypted payload too short")

    msg_len = struct.unpack("!I", plaintext[16:20])[0]
    xml_bytes = plaintext[20 : 20 + msg_len]
    receive_id = plaintext[20 + msg_len :].decode("utf-8")
    xml_text = xml_bytes.decode("utf-8")
    return xml_text, receive_id


def verify_signature(token: str, timestamp: str, nonce: str, value: str, msg_signature: str) -> bool:
    parts = [token, timestamp, nonce, value]
    parts.sort()
    sha = hashlib.sha1("".join(parts).encode("utf-8")).hexdigest()
    return hmac.compare_digest(sha, msg_signature)


def xml_to_dict(xml_text: str) -> dict[str, Any]:
    root = ET.fromstring(xml_text)
    result: dict[str, Any] = {}
    for child in root:
        result[child.tag] = child.text or ""
    return result


def extract_content(parsed: dict[str, Any]) -> str:
    msg_type = parsed.get("MsgType", "")
    if msg_type == "text":
        return parsed.get("Content", "")
    if msg_type == "image":
        return parsed.get("PicUrl", "")
    if msg_type == "voice":
        return parsed.get("MediaId", "")
    if msg_type == "video":
        return parsed.get("MediaId", "")
    if msg_type == "file":
        return parsed.get("MediaId", "")
    if msg_type == "event":
        return parsed.get("Event", "")
    return parsed.get("Content", "")


def save_record(source: str, raw_xml: str, parsed: dict[str, Any]) -> dict[str, Any]:
    record = {
        "received_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "source": source,
        "msg_type": parsed.get("MsgType", ""),
        "from_user": parsed.get("FromUserName", ""),
        "to_user": parsed.get("ToUserName", ""),
        "create_time": parsed.get("CreateTime", ""),
        "content": extract_content(parsed),
        "msg_id": parsed.get("MsgId", parsed.get("MsgId64", "")),
        "raw_xml": raw_xml,
        "raw_payload": parsed,
    }

    with JSONL_PATH.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")

    conn = sqlite3.connect(DB_PATH)
    try:
        conn.execute(
            """
            INSERT INTO inbound_messages (
                received_at, source, msg_type, from_user, to_user,
                create_time, content, msg_id, raw_xml, raw_payload
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                record["received_at"],
                record["source"],
                record["msg_type"],
                record["from_user"],
                record["to_user"],
                record["create_time"],
                record["content"],
                record["msg_id"],
                record["raw_xml"],
                json.dumps(record["raw_payload"], ensure_ascii=False),
            ),
        )
        conn.commit()
    finally:
        conn.close()

    return record


def maybe_run_parser(record: dict[str, Any]) -> None:
    if not ORDER_PARSER_CMD:
        return
    import subprocess

    payload = json.dumps(record, ensure_ascii=False)
    logger.info("running ORDER_PARSER_CMD")
    subprocess.run(ORDER_PARSER_CMD, input=payload, text=True, shell=True, check=False)


@app.on_event("startup")
def startup() -> None:
    ensure_db()
    logger.info("db ready at %s", DB_PATH)
    logger.info("jsonl ready at %s", JSONL_PATH)


@app.get("/health")
def health() -> dict[str, Any]:
    return {
        "ok": True,
        "app": APP_NAME,
        "time": datetime.now().astimezone().isoformat(timespec="seconds"),
        "has_token": bool(WECHATWORK_TOKEN),
        "has_aes_key": bool(WECHATWORK_ENCODING_AES_KEY),
        "has_receive_id": bool(WECHATWORK_RECEIVE_ID),
        "db_path": str(DB_PATH),
        "jsonl_path": str(JSONL_PATH),
    }


@app.get("/wecom/callback")
def verify_url(
    msg_signature: str = Query(...),
    timestamp: str = Query(...),
    nonce: str = Query(...),
    echostr: str = Query(...),
):
    if not WECHATWORK_TOKEN or not WECHATWORK_ENCODING_AES_KEY:
        raise HTTPException(status_code=500, detail="missing WECHATWORK_TOKEN / WECHATWORK_ENCODING_AES_KEY")

    if not verify_signature(WECHATWORK_TOKEN, timestamp, nonce, echostr, msg_signature):
        raise HTTPException(status_code=403, detail="signature verify failed")

    try:
        plain, receive_id = decrypt_wecom(echostr, WECHATWORK_ENCODING_AES_KEY)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"decrypt echostr failed: {exc}") from exc

    if WECHATWORK_RECEIVE_ID and receive_id != WECHATWORK_RECEIVE_ID:
        raise HTTPException(status_code=403, detail=f"receive_id mismatch: {receive_id}")

    return PlainTextResponse(plain)


@app.post("/wecom/callback")
async def receive_callback(
    request: Request,
    msg_signature: str = Query(...),
    timestamp: str = Query(...),
    nonce: str = Query(...),
):
    if not WECHATWORK_TOKEN or not WECHATWORK_ENCODING_AES_KEY:
        raise HTTPException(status_code=500, detail="missing WECHATWORK_TOKEN / WECHATWORK_ENCODING_AES_KEY")

    body = await request.body()
    envelope = body.decode("utf-8", errors="ignore")

    try:
        env_parsed = xml_to_dict(envelope)
        encrypted = env_parsed["Encrypt"]
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"bad callback xml: {exc}") from exc

    if not verify_signature(WECHATWORK_TOKEN, timestamp, nonce, encrypted, msg_signature):
        raise HTTPException(status_code=403, detail="signature verify failed")

    try:
        plain_xml, receive_id = decrypt_wecom(encrypted, WECHATWORK_ENCODING_AES_KEY)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"decrypt callback failed: {exc}") from exc

    if WECHATWORK_RECEIVE_ID and receive_id != WECHATWORK_RECEIVE_ID:
        raise HTTPException(status_code=403, detail=f"receive_id mismatch: {receive_id}")

    parsed = xml_to_dict(plain_xml)
    record = save_record("wecom_callback", plain_xml, parsed)
    maybe_run_parser(record)
    logger.info("saved msg_type=%s msg_id=%s", record["msg_type"], record["msg_id"])
    return PlainTextResponse("success")


@app.get("/messages/latest")
def latest(limit: int = 10):
    limit = max(1, min(limit, 100))
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            "SELECT received_at, source, msg_type, from_user, to_user, create_time, content, msg_id FROM inbound_messages ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
    finally:
        conn.close()
    return JSONResponse([dict(row) for row in rows])


@app.post("/dev/manual-ingest")
@app.post("/debug/ingest-text")
async def manual_ingest(request: Request):
    """Development-only helper for local smoke tests before WeCom callback is wired."""
    payload = await request.json()
    parsed = {
        "MsgType": payload.get("msg_type", "text"),
        "FromUserName": payload.get("from_user", payload.get("sender", "manual")),
        "ToUserName": payload.get("to_user", "relay"),
        "CreateTime": str(int(time.time())),
        "Content": payload.get("content", ""),
        "MsgId": payload.get("msg_id", f"manual-{int(time.time() * 1000)}"),
    }
    raw_xml = "<xml>" + "".join(f"<{k}><![CDATA[{v}]]></{k}>" for k, v in parsed.items()) + "</xml>"
    record = save_record("manual_ingest", raw_xml, parsed)
    maybe_run_parser(record)
    return JSONResponse(record)
