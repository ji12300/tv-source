# tv-source

影视仓 / TVBox 多仓配置。

## 电视端地址

完整版（11 源）：

```
https://gh-proxy.com/https://raw.githubusercontent.com/ji12300/tv-source/main/index.json
```

精简版（6 源，老盒子用）：

```
https://gh-proxy.com/https://raw.githubusercontent.com/ji12300/tv-source/main/index-lite.json
```

## 自动同步

`scripts/sync_sources.py` 由 GitHub Actions 每天 08:30 / 20:30（北京时间）自动执行：

- 巡检 `index.json` 里每个源，统计站点 / 直播数，检查 jar 可下载且 md5 匹配
- **301/302 永久跳转自动纠正**：上游改路径时自动把 index.json 改成最终地址
- 六六（上游是相对路径源）每天从 `raw.liucn.cc/box/m.json` 重新生成绝对化快照 `sources/liuliu.json`
- 巡检结果写入 `status.json`；有变化才提交

手动触发：仓库 Actions → Sync TV sources → Run workflow。
