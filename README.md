# TG Mirror · 频道搬运控制台

Telegram 源频道 → 自己频道 的全自动搬运服务，带 Web 前台。
**不需要源频道会员**：链接从 telegra.ph 公开资源页自行解析（115 分享 / ED2K）。

## 功能

| 模块 | 说明 |
|---|---|
| 实时搬运 | 监听源频道新消息，秒级搬到目标频道 |
| 历史回填 | 按条数把源频道最近 N 条搬过去 |
| **正文直链提取** | 消息正文里的 ed2k / magnet / 115 / quark / alipan / 189 / 123pan / 百度网盘，正则直接抽，**任何频道通用，零依赖** |
| 自动解链 | 正文没有链接时，打 `telegra.ph/<片名>-<MM-DD>`（自动试 `date-1`/`date+1`/`-2`/`-3`） |
| 补链 | 之前没解析出链接的，回源消息重抽 → 再试资源页，然后 `edit_message` 补回去 |
| 去重 | SQLite `UNIQUE(src, src_msg)`，重跑不重发 |
| 频控 | 默认 2.5s/条 + FloodWait 自动退避 |
| 前台 | 状态 / 配置 / 控制 / 记录表 / 实时日志，密码保护 |

### 链接解析优先级

```
1. 正文里已有 ed2k / magnet / 网盘链接   →  直接抽，不追加任何东西（最快、最准）
2. 正文没有                              →  打 telegra.ph/<片名>-<MM-DD> 公开页
3. 都没有                                →  标记 no_links，之后可「补链」
```

第一档对**任何频道**都成立（只要对方正文贴了链接），第二档只对这套"建 telegra.ph 镜像页"的体系有效。

实测本频道 14175 条影视条目中 **11252 条（79.4%）正文自带链接**，可直接提取：ed2k 6670 / 网盘分享 5346 / 磁力 8。

## 部署（Docker）

```bash
git clone <repo> tg-mirror && cd tg-mirror
docker compose up -d --build
```

访问 `http://<host>:8099`，密码见 `docker-compose.yml` 的 `APP_PASSWORD`。

## 首次配置（页面上做）

1. 填 `api_id` / `api_hash`（https://my.telegram.org → API development tools）→ 保存配置
2. 填手机号 → **发送登录验证码** → App 内收码 → 填码 → **登录账号**
3. 源频道填 `Ms20260601`（多个用逗号分隔）
4. 目标频道填 `@your_channel` 或 `-100xxxxxxxxxx`，**账号必须是该频道的管理员且有「发布消息」权限**
5. 保存配置 → 点「启动实时」；或先「回填 50」看效果

## 目录结构

```
app/
  main.py        FastAPI 路由 + 鉴权
  engine.py      Telethon 镜像引擎（live / backfill / retry）
  telegraph.py   telegra.ph 资源页解析
  store.py       SQLite 记录与去重
  config.py      配置持久化
  static/        前台（原生 HTML/CSS/JS，无构建）
data/            挂载卷：config.json / mirror.db / bot.session
```

## 常用运维

```bash
docker compose logs -f            # 看日志
docker compose restart            # 重启
docker compose up -d --build      # 改代码后重建
```

## 说明

- `data/bot.session` 是登录凭据，**不要提交到任何仓库**（已在 .dockerignore / .gitignore 里排除）
- 源频道若改成「禁止转发」或转私密，搬运会失效（脚本按公开频道设计）
- Telegram 频道发送上限约 20 条/分钟，`delay` 不建议低于 2
