# 企业微信中转 POC（最小可用版）

目标：

- 你在微信里看到有用文字
- **逐条**转发 / 复制到企业微信自建应用
- 后端直接接收并保存每一条内容
- 后续再接你的订单解析逻辑

这版的重点只有一个：

**先把“内容进入自动化”跑通。**

不追求：
- 还原原微信时间线
- 企微群聊天记录导出
- 一上来支持图片/语音/附件全自动

---

## 已实现

- 企业微信回调 URL 验证：`GET /wecom/callback`
- 企业微信消息回调接收：`POST /wecom/callback`
- AES 解密与签名校验
- 原始消息写入 `jsonl`
- 结构化消息写入 `sqlite + jsonl`
- 本地调试入口：`POST /debug/ingest-text`
- 可选：收到文本后自动调用你的订单解析脚本

---

## 目录

- `app.py`：主服务
- `wecom_crypto.py`：企微签名/解密
- `.env.example`：配置模板
- `run_local.sh`：本地启动脚本
- `Procfile`：Railway / Render 可直接识别
- `data/messages.db`：sqlite 数据库
- `data/messages.jsonl`：结构化消息日志

---

## 1. 你要先做的事

### 企业微信后台
创建一个**自建应用**，例如：`订单中转`

需要记下：
- `CorpID`
- `AgentId`
- `Secret`
- `Token`
- `EncodingAESKey`

然后在“接收消息与事件”里，后面把回调地址填成：

```text
https://你的公网地址/wecom/callback
```

---

## 2. 本地启动

```bash
cd /home/node/.openclaw/workspace/main/output/temp/wecom-relay-poc
bash run_local.sh
```

脚本会：
- 优先尝试创建 `.venv`
- 如果这台机器没有 `python3-venv`，会自动退回到 `pip3 --user` 安装
- 自动生成 `.env`

---

## 3. 配置 `.env`

复制模板：

```bash
cp .env.example .env
```

最少填这几个：

```env
WECOM_TOKEN=你的Token
WECOM_ENCODING_AES_KEY=你的43位EncodingAESKey
WECOM_CORP_ID=你的CorpID
WECOM_AGENT_ID=你的AgentId
WECOM_SECRET=你的Secret
PORT=8000
```

### 可选配置

```env
# 自定义数据目录
WECOM_DATA_DIR=./data

# 收到文本后自动调用你的订单解析脚本
ORDER_PIPELINE_CMD=python3 /绝对路径/your_parser.py
```

---

## 4. 本地先做不依赖企微的自测

### 健康检查

```bash
curl http://127.0.0.1:8000/health
```

### 模拟写入一条文本

```bash
curl -X POST http://127.0.0.1:8000/debug/ingest-text \
  -H 'Content-Type: application/json' \
  -d '{"content":"客户要500个，蓝色，周五前交","sender":"manual-forward"}'
```

成功后检查：

```bash
tail -n 5 data/messages.jsonl
sqlite3 data/messages.db 'select received_at,msg_type,content from inbound_messages order by id desc limit 5;'
```

---

## 5. 线上部署（最省事）

你不一定非要自己买域名。

可选平台：
- Railway
- Render

这两个平台都会给你一个公网 HTTPS 地址。

只要把这个目录部署上去，然后把环境变量填进去，再把企微回调地址指向：

```text
https://你的地址/wecom/callback
```

就够了。

---

## 6. 运行后的数据长什么样

### `data/messages.jsonl`

```json
{
  "received_at": "2026-04-07T20:52:10+08:00",
  "source": "wecom_callback",
  "msg_type": "text",
  "from_user": "zhangsan",
  "to_user": "relay-app",
  "create_time": "1712491200",
  "content": "客户要500个，蓝色，周五前交",
  "msg_id": "1234567890",
  "raw_xml": "<xml>...</xml>",
  "raw_payload": {
    "MsgType": "text",
    "Content": "客户要500个，蓝色，周五前交"
  }
}
```

### `data/messages.db`
表名：`inbound_messages`

字段：
- `received_at`
- `source`
- `msg_type`
- `from_user`
- `to_user`
- `create_time`
- `content`
- `msg_id`
- `raw_xml`
- `raw_payload`

---

## 7. 接你的订单脚本

如果你已经有订单解析脚本，可以配置：

```env
ORDER_PIPELINE_CMD=python3 /绝对路径/your_parser.py
```

当前行为：
- 收到消息后会自动调用这个命令
- 输入内容是完整 `record` 的 JSON 字符串
- 不会阻塞太久，适合先做轻量解析

---

## 8. 这版故意没做的东西

- 图片下载
- 语音转写
- 文件下载
- 去重规则
- Web 管理后台
- 反向给企微回消息
- 自动化部署脚本

这些等你把**“逐条转发 → 自动落库”**跑通后再加。

---

## 9. 你真正需要人工介入的点

如果后面卡住，大概率卡在这几件事：

1. 企业微信后台 URL 验证不过
2. `Token / EncodingAESKey / CorpID` 填错
3. 公网 HTTPS 地址没通
4. 自建应用本身没有按预期收到消息

代码这边我已经先搭好了。你现在最值得先验证的是：

**你能不能把一条文本发进这个自建应用，并让回调稳定落到你的服务里。**
