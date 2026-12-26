# tv-source

影视仓 / TVBox 多仓配置（11 个源，共 948 站 / 38 组直播）。

## 电视端地址（推荐）

完整版（11 源）：

```
https://jsd.onmicrosoft.cn/gh/ji12300/tv-source@main/index-v10.json
```

备用通道（内容相同，国内略慢）：

```
https://fastly.jsdelivr.net/gh/ji12300/tv-source@main/index-v10.json
```

精简版（6 源，老盒子用）：

```
https://jsd.onmicrosoft.cn/gh/ji12300/tv-source@main/index-lite.json
```

> 改了文件名 / 内容后如果电视还显示旧内容，先"删除仓库再重新添加"，或长按确认键 3 秒清缓存。
> 注意：jsd.onmicrosoft.cn 对单文件有 1MB 上限（超过会被截断），所以大于 1MB 的 jar 仍走原站地址。

## 源清单

| 源 | 站点 | 直播 | 配置 | spider jar |
|---|---|---|---|---|
| 摸鱼 | 101 | 1 | 原站 | 原站（kstore，0.2s） |
| 盒子迷·饭太硬 | 50 | 6 | jsd 托管 | 第三方图床（0.2s） |
| 盒子迷·王小二 | 79 | 1 | jsd 托管 | 第三方图床（0.2s） |
| 盒子迷·肥猫 | 48 | 1 | jsd 托管 | 第三方图床（0.2s） |
| 盒子迷·禁止贩卖 | 60 | 10 | jsd 托管 | jsd 托管（0.3s） |
| 小马 | 62 | 10 | jsd 托管 | jsd 托管（0.3s） |
| 刺桐娱乐 | 165 | 1 | jsd 托管 | 原站（1.67MB，约 5-10s） |
| 六六 | 234 | 3 | jsd 托管 | jsd 托管（0.3s） |
| 宝盒 | 77 | 1 | jsd 托管 | jsd 托管（0.2s）；42 个 js/py/json 资源也搬 jsd |
| L佬 | 45 | 4 | jsd 托管 | jsd 托管（0.3s） |
| 动漫 | 27 | 0 | 原站 | 原站（0.4s） |

## 自动同步

`scripts/sync_sources.py` 由 GitHub Actions 每天 08:30 / 20:30（北京时间）自动执行：

- 巡检 `index.json` 里每个源，统计站点 / 直播数，检查 jar 可下载且 md5 匹配
- **301/302 永久跳转自动纠正**：上游改路径时自动把 index.json 改成最终地址
- 六六从 `raw.liucn.cc/box/m.json` 每天重新生成绝对化快照；宝盒 / 小马 / 刺桐 / L佬 每天从上游重新生成托管快照（spider 自动换成 jsd 托管 jar，上游换 jar 版本时自动回退原址）
- 巡检结果写入 `status.json`；有变化才提交

手动触发：仓库 Actions → Sync TV sources → Run workflow。
