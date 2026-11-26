# Bambu Lab Team Print Queue · 拓竹多人共享打印队列

公司里几位同事共用一台拓竹 H3C 时，每个人都能用自己的账号交单，看到谁在打、谁该取件、下一盘轮到谁。上一盘取件清盘后，下一位核对板材、喷嘴和耗材，在 Bambu Studio 里开打。试装结果可以按零件记回原单，勾选共享后同事就能查到。

Plate Relay is a self-hosted, multi-user print queue for teams sharing one Bambu Lab 3D printer. Each teammate can submit a 3MF file, see whose turn it is, and confirm the plate is clear for the next person. Start prints in Bambu Studio.

![两位示例用户的共享打印台：第一盘待取件，第二盘已排队](docs/workbench.png)

## 工作流程

1. **交一盘**。成员登录，上传单盘 `.3mf` 工程或 `.gcode.3mf`，填写材料、喷嘴、板材和本盘要求。工单按提交顺序排队。
2. **现场开打**。队首提交人或值班员确认设备空闲、板面清空和材料匹配，接手工单。下载原文件，在自己的 Bambu Studio 中切片或打开预切片，核对最终发送预览。实机启动后，在工单点「已在实机开打」。
3. **取件交接**。实机结束或中止后登记结果。选择了飞书提醒的提交人可收到仅含单号的取件私信。上一盘完成清盘后，队首提交人可以接手；有两单操作权的值班员也可以一次确认清盘并接手指定的下一单。若队首已变化，页面要求重新确认。
4. **记录实物反馈**。按零件写下观察、试验条件和下次做法。失败、无改善和成功都可以记录。勾选共享后，同事能在经验页查到，团队工具可用只读 JSON 获取。

公开版的设备状态由现场人员登记。服务器检查文件格式、包内路径和刀路文件数量，保存原件与 SHA-256；最终发送刀路、装料和实物效果由现场核对。可编辑工程请在 Studio 选择正确的盘并完成切片。多料逐件打印还需核对每个实物的完整起止层、换头次数、擦料塔与分段床温。此发行版的实机发送、参数预览均在操作者自己的 Studio 中完成。

## 用 Docker Compose 部署

需要 Docker Engine 和 Docker Compose v2。在有持久磁盘的主机上运行：

```sh
git clone https://github.com/rxdage/bambu-lab-team-print-queue.git plate-relay
cd plate-relay
docker compose up -d --build --wait
docker compose exec relay python -m plate_relay add-user desk --role operator
docker compose exec relay python -m plate_relay add-user maker
```

两条建号命令会分别提示设置密码。用浏览器打开 [本机打印台](http://127.0.0.1:8000)，用各自账号登录。值班员可在「现场配置」登记目前的喷嘴、板材、耗材和核对时间。运行 `python examples/make_sample.py cube.3mf` 可以生成一个 12 mm 的教学立方体，用来从提交走到反馈。

Compose 默认将 Web 端口绑定到本机回环地址。团队共用时，将内网 HTTPS 反向代理指向该端口，并在 Compose 同目录的 `.env` 设置 `PLATE_COOKIE_SECURE=1`；若代理在另一台主机，可用 `PLATE_BIND` 指定服务器内网接口。改完使用 `docker compose up -d` 应用。主机端口可通过 `PLATE_PORT` 调整。

## Python 直接部署

使用 Python 3.12，创建并激活虚拟环境后运行：

```sh
python -m pip install --require-hashes -r requirements.txt
python -m plate_relay add-user desk --role operator
python -m plate_relay add-user maker
python -m plate_relay serve
```

服务使用 Waitress。默认监听 `127.0.0.1:8000`；`PLATE_HOST`、`PLATE_PORT` 和 `PLATE_DATA` 分别指定监听地址、端口和数据目录。启动服务与建号时应指向同一数据目录。

## 权限与持久化

| 内容 | 可见范围 |
| --- | --- |
| 工单名称、提交人、本盘要求、队列状态、现场配置 | 已登录团队成员 |
| 工程与切片原件、文件摘要、仅本单反馈 | 提交人和值班员 |
| 勾选共享的反馈 | 团队成员，及持有只读同步令牌的工具 |
| 飞书取件私信 | 绑定的提交人，仅含单号和取件提示 |

数据库包含账号、上传的原文件、交接历史和反馈。Compose 使用命名卷 `relay-data`，重建容器会复用该卷。本机部署默认使用当前目录下的 `data/`。备份时停止服务，复制完整数据目录，再启动服务；恢复时停服务，将同一份完整备份放回原数据卷或数据目录。每盘上限 64 MiB，根据上传量为持久卷预留空间。重置密码使用 `python -m plate_relay reset-password 用户名`，该用户已登录的会话随即失效。

## 可选接入

**飞书取件提醒**。在自己的飞书租户创建具备机器人能力的企业自建应用，启用以机器人身份发消息的权限（`im:message:send_as_bot`），发布应用并让收件人处于可用范围。在部署环境设置 `FEISHU_APP_ID` 与 `FEISHU_APP_SECRET`，再用 `python -m plate_relay set-recipient 用户名 open_id` 绑定该应用下的收件人。提交人勾选提醒后才发送。网页会显示投递结果，临时失败会重试。无需飞书也可从队列完成全部交接。[飞书发送消息 API](https://open.feishu.cn/document/server-docs/im-v1/message/create)

**团队工具和 AI**。在部署环境配置随机的 `PLATE_SYNC_TOKEN`（至少 32 个字符），向 `GET /api/snapshot` 发送 `Authorization: Bearer <token>`。返回人工登记的现场配置、未结束的工单编号及状态、明确共享的经验。已登录成员也可在同源浏览器访问。请将令牌交给获准读取团队资料的工具。

## 验证

`python -m unittest discover -s tests -v` 检查按序接单、并发争用、重复提交、过期交接、文件权限、反馈可见范围和通知投递。GitHub Actions 会从空卷构建容器，用两个浏览器会话完成交接和共享反馈，再重建容器并核对持久化数据。浏览器用例登记的打印状态是模拟操作。

## 许可

[MIT](LICENSE)。本项目独立开发。Bambu Studio 和相应打印机由部署者另行安装、配置和使用。
