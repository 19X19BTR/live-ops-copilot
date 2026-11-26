# 运维手册（RUNBOOK）

> 给接手这个系统的客户运维看。目标：**不看代码也能启停、备份、排障、回滚。**

## 1. 这是个什么系统

一个单机 Web 应用：

| 组件 | 说明 |
|---|---|
| 程序 | Python 标准库实现，无第三方依赖 |
| 数据 | 单个 SQLite 文件（默认 `data/liveops.db`） |
| 服务 | 单进程 HTTP，默认只监听 `127.0.0.1:8000` |
| 前端 | 静态 HTML/JS，打包在程序里，无 CDN |

部署形态：`python3 -m liveops serve`（可交给 systemd 托管，见 `deploy/liveops.service`）。

## 2. 启动与停止

### systemd 托管（推荐）

```bash
sudo systemctl start liveops     # 启动
sudo systemctl stop liveops      # 停止
sudo systemctl restart liveops   # 重启（导入数据后不需要重启）
sudo systemctl status liveops    # 看状态
sudo journalctl -u liveops -f    # 实时看日志
```

### 手动前台启动（排障用）

```bash
cd /opt/liveops
python3 -m liveops serve --db /var/lib/liveops/data.db --port 8000
```

### 手动后台启动（没有 systemd 时）

```bash
nohup python3 -m liveops serve --db /var/lib/liveops/data.db --port 8000 \
  >> /var/lib/liveops/liveops.log 2>&1 &
```

停止：`pkill -f "liveops serve"`（或记录 PID 后 `kill <pid>`）。

## 3. 部署前自检

```bash
python3 -m liveops doctor
```

输出 5 项检查：Python 版本、SQLite、数据目录可写、Web 资源、端口 8000 是否可用。
**任何一项 ✗ 都不要继续部署**，按提示先处理。

## 4. 数据备份与恢复

数据只有一个文件，备份就是拷文件。**必须在服务停止时拷**，否则可能拿到写了一半的库。

### 备份

```bash
sudo systemctl stop liveops
sqlite3 /var/lib/liveops/data.db ".backup '/backup/liveops-$(date +%F).db'"
sudo systemctl start liveops
```

> 用 `.backup` 而不是 `cp`：它会保证一致性，即使进程还在跑也安全。

### 恢复

```bash
sudo systemctl stop liveops
cp /backup/liveops-2026-11-27.db /var/lib/liveops/data.db
sudo systemctl start liveops
```

### 建议的备份策略

| 项 | 建议 |
|---|---|
| 频率 | 每天一次（数据一天只变几次） |
| 保留 | 14 天 |
| 位置 | 另一块盘或客户 NAS，不要和数据同盘 |

## 5. 导入数据出错了怎么办

导入是**整批事务**：任何一行有问题，整批回滚，库里不会留半份数据。所以不用手动清理。

常见错误与处理：

| 报错 | 原因 | 处理 |
|---|---|---|
| `缺少必需的列：支付金额…实际读到的列：…` | 导出模板不对 | 按报错里的列名对照，补上列 |
| `第 12 行：时间格式不支持` | 有单元格是文本/日期格式混用 | 用 Excel 统一成 `YYYY-MM-DD HH:MM:SS` |
| `第 8 行：数值格式不对` | 单元格里有空格、中文单位之外的东西 | 清理该单元格 |
| `场次不存在` | 订单先导入了，但场次还没导 | **先导场次，再导订单**（订单要按时间归场） |

## 6. 常见故障

### 打不开页面

```bash
curl -s http://127.0.0.1:8000/api/health
```

| 结果 | 判断 |
|---|---|
| 返回 JSON | 服务正常 → 问题在 nginx/网络/浏览器 |
| `Connection refused` | 服务没起来 → `systemctl status liveops` 看日志 |
| 401 | 实例开了 token，前端需要填 token |

### 端口被占用

```bash
ss -lntp | grep 8000
```

换端口：`--port 8001`，同时改 nginx 反代。

### 导入报 413

请求体超过 8 MB。拆成几个 CSV 分开导（比如按月拆订单）。

### 数据看起来不对

先确认场次号与日期是否匹配（订单是按「下单时间落在开播~下播区间」归场的）。
跨场订单（23:50 下单、次日 00:10 支付）目前会归到下单那一场，这是已知限制。

### 磁盘写满

SQLite 小，几十万单也就几十 MB。磁盘满通常是日志或备份堆积：

```bash
du -sh /var/lib/liveops/* | sort -h
journalctl --vacuum-time=7d     # 清 7 天前的日志
```

## 7. 回滚

保留上一版本目录，切软链接再重启：

```bash
sudo systemctl stop liveops
cd /opt
mv liveops liveops.broken
ln -s /opt/liveops-previous liveops
sudo systemctl start liveops
```

数据库结构向后兼容（只加表/加列不改旧列），所以**回滚程序不需要回滚数据库**；
如果确实要回滚数据，用第 4 节的备份恢复。

## 8. 升级

```bash
cd /opt
cp -r liveops liveops-previous          # 留一份上版本
cd liveops && git pull                  # 或解压新包
python3 -m liveops doctor               # 自检
sudo systemctl restart liveops
curl -s http://127.0.0.1:8000/api/health
```

## 9. 安全注意事项

1. **默认只监听 127.0.0.1**：不要改成 `0.0.0.0` 而不设 token——程序会拒绝启动，这是故意的
2. 对外暴露一律走 nginx + HTTPS，见 `deploy/nginx.conf.example`
3. 不要把数据库文件（`data.db`）放到 Web 可访问目录
4. 系统里有客户经营数据，账号权限按最小授权给
5. 定期检查数据目录权限：`chmod 750`，属主为运行账号

## 10. 什么时候该找我（交付方）

| 情况 | 处理 |
|---|---|
| 想改指标口径 / 加规则 | 改 `examples/rules.json`（不用改代码），或找我加规则 |
| 想接平台 API 自动导数据 | 需要资质审核，找我评估 |
| 提示「约束下不可行」 | 这是排品约束算不出可行解，可以放宽价格带或占比上限 |
| 数据量上到百万单 | 需要加索引或换存储，找我评估 |
