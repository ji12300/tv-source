# -*- coding: utf-8 -*-
"""影视仓源自动巡检与自愈
- 逐个请求 index.json 里的源，解析站点/直播数
- 301/302 永久跳转 -> 自动把 index.json / index-lite.json 的地址改成最终地址（如盒子迷加斜杠）
- 校验 spider 的 jar（信息性：下载耗时/大小/是否完整/md5）
- 六六（相对路径源）-> 从上游 raw.liucn.cc 重新生成绝对化快照 sources/liuliu.json
- 输出 status.json；仅当配置有变化或源异常（配置抓不到/解析失败/md5 不符/站点骤降）才标记 dirty
仅用标准库 + 系统 curl，可在 GitHub Actions 与本地直接运行。
"""
import json, re, os, sys, subprocess, hashlib, tempfile, datetime, urllib.parse

UA = "okhttp/3.12.0"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
IDX = os.path.join(ROOT, "index.json")
LITE = os.path.join(ROOT, "index-lite.json")
STATUS = os.path.join(ROOT, "status.json")
LL_UPSTREAM = "https://raw.liucn.cc/box/m.json"
LL_OUT = os.path.join(ROOT, "sources", "liuliu-v3.json")
BH_UPSTREAM = "https://fastly.jsdelivr.net/gh/guot55/yg@main/pg/bh.json"
BH_OUT = os.path.join(ROOT, "sources", "baohe-v3.json")
# 宝盒站点大量引用 bitbucket 上的 js/py/json/jar（国内电视几乎拉不动），统一改走 jsd 托管副本
BH_ASSETS_UP = "https://bitbucket.org/guot55/ygbh/raw/main/pro/"
BH_ASSETS_URL = f"https://jsd.onmicrosoft.cn/gh/ji12300/tv-source@main/sources/baohe_assets/pro/"
XM_UPSTREAM = "https://szyyds.cn/tv/x.json"
XM_OUT = os.path.join(ROOT, "sources", "xiaoma.json")
CT_UPSTREAM = "https://www.cttv.vip/ys/json/ctys.json"
CT_OUT = os.path.join(ROOT, "sources", "citong.json")
LAO_UPSTREAM = "https://android.lushunming.qzz.io/json/index.json"
LAO_OUT = os.path.join(ROOT, "sources", "lao.json")

# jsDelivr 托管（.txt 后缀：jsDelivr 对 .jar 返回 403）
JSD = "https://jsd.onmicrosoft.cn/gh/ji12300/tv-source@main"
HOST_JARS = {
    "fty": ("sources/jars/fty-3d161697.txt", "3d161697458ecbcd2651a749db761ba1"),
    "vox": ("sources/jars/vox-a94b59e1.txt", "a94b59e118b0c15945abe22c7a9e34bf"),
    "xm": ("sources/jars/xm-4ce29ce2.txt", "4ce29ce27eeff6a73a230dd92d98ba0c"),
    "lao": ("sources/jars/lao-d030218b.txt", "d030218be9ddb9541ba61e05858a702e"),
}

OK_STATUS = ("ok", "multi")


def host_spider(sp, key):
    """把 spider 换成 jsDelivr 托管的同字节 jar；上游 jar 换版本时回退上游地址"""
    sp = (sp or "").strip()
    if not key:
        return sp, False
    host_path, host_md5 = HOST_JARS[key]
    host_url = f"{JSD}/{host_path};md5;{host_md5}"
    cur_md5 = sp.split(";md5;")[1].split(";")[0].strip().lower() if ";md5;" in sp else ""
    if cur_md5 and cur_md5 != host_md5:
        return sp, False
    if not cur_md5:
        info = curl_jar(sp.split(";")[0], 40)
        if not info or info["md5"].lower() != host_md5:
            return sp, False
    return host_url, True


def idna_url(u):
    p = urllib.parse.urlsplit(u)
    h = p.hostname or ""
    try:
        h = h.encode("idna").decode()
    except Exception:
        pass
    port = f":{p.port}" if p.port else ""
    return urllib.parse.urlunsplit((p.scheme, h + port,
                                    urllib.parse.quote(p.path, safe="/%:@"),
                                    urllib.parse.quote(p.query, safe="=&%:/"), ""))


def norm_url(u):
    """规范化：解码 punycode 主机 + percent 路径，用于判断是否发生真实跳转"""
    p = urllib.parse.urlsplit(u)
    h = p.hostname or ""
    try:
        if h.startswith("xn--"):
            h = h.encode("ascii").decode("idna")
    except Exception:
        pass
    return urllib.parse.urlunsplit((p.scheme.lower(), h.lower(), urllib.parse.unquote(p.path), p.query, ""))


def curl_body(url, timeout=25, tries=3):
    """返回 (http_code, body_bytes, effective_url, seconds)"""
    last = (0, b"", url, 0.0)
    for _ in range(tries):
        tmp = tempfile.mktemp(suffix=".bin")
        cmd = ["curl", "-sS", "-m", str(timeout), "-A", UA, "-g", "-L", "--max-redirs", "5",
               "-o", tmp, "-w", "\n__META__%{http_code} %{url_effective} %{time_total}", idna_url(url)]
        r = subprocess.run(cmd, capture_output=True)
        try:
            raw = open(tmp, "rb").read()
            os.remove(tmp)
        except Exception:
            raw = b""
        meta = r.stdout[-300:].decode("utf-8", "ignore")
        m = re.search(r"__META__(\d+)\s+(\S+)\s+([\d.]+)", meta)
        if not m:
            last = (0, raw, url, 0.0)
            continue
        code, eff, sec = int(m.group(1)), m.group(2), float(m.group(3))
        last = (code, raw, eff, sec)
        if code == 200 and raw:
            break
    return last


def clean_json(t):
    t = t.lstrip("\ufeff").lstrip()
    t = re.sub(r"^[ \t]*//[^\n]*", "", t, flags=re.M)
    t = re.sub(r"/\*.*?\*/", "", t, flags=re.S)
    t = re.sub(r",\s*}", "}", t)
    t = re.sub(r",\s*]", "]", t)
    return re.sub(r"[\x00-\x1f]", "", t)


def curl_jar(url, timeout=40):
    """下载 jar，返回 http/size/expected/complete/zip/md5/sec，失败返回 None"""
    tmp = tempfile.mktemp(suffix=".jar")
    cmd = ["curl", "-sS", "-m", str(timeout), "-A", UA, "-g", "-L", "--max-redirs", "5",
           "-D", tmp + ".h", "-o", tmp,
           "-w", "%{http_code} %{size_download} %{time_total}", idna_url(url)]
    r = subprocess.run(cmd, capture_output=True)
    try:
        m = re.search(r"(\d+)\s+(\d+)\s+([\d.]+)", r.stdout.decode("utf-8", "ignore"))
        if not m:
            return None
        code, size, sec = int(m.group(1)), int(m.group(2)), float(m.group(3))
        b = open(tmp, "rb").read()
        hdr = open(tmp + ".h", "r", encoding="iso-8859-1", errors="ignore").read()
        cl = re.findall(r"(?i)content-length:\s*(\d+)", hdr)
        expected = int(cl[-1]) if cl else size
        return {"http": code, "size": size, "expected": expected, "sec": sec,
                "zip": b[:2] == b"PK", "md5": hashlib.md5(b).hexdigest().upper(),
                "complete": size >= expected and size > 0}
    except Exception:
        return None
    finally:
        for p in (tmp, tmp + ".h"):
            try:
                os.remove(p)
            except OSError:
                pass


def absolutize(d, base):
    cnt = [0]

    def ab(s):
        new, k = re.subn(r"(^|\$\$\$|\|)\./", lambda m: m.group(1) + base, s)
        cnt[0] += k
        return new

    def walk(o):
        if isinstance(o, dict):
            return {k: walk(v) for k, v in o.items()}
        if isinstance(o, list):
            return [walk(v) for v in o]
        if isinstance(o, str):
            return ab(o)
        return o

    return walk(d), cnt[0]


def sync_liuliu():
    """六六：从上游抓原始配置，绝对化后写 sources/liuliu.json"""
    code, raw, eff, sec = curl_body(LL_UPSTREAM, 30, 3)
    if code != 200 or not raw:
        return {"ok": False, "note": f"上游不可达 http={code}"}
    try:
        d = json.loads(clean_json(raw.decode("utf-8", "ignore")))
    except Exception as e:
        return {"ok": False, "note": f"上游解析失败 {str(e)[:40]}"}
    base = "https://raw.liucn.cc/box/"
    sp = (d.get("spider") or "").strip()
    md5 = sp.split(";md5;")[1].split(";")[0].strip() if ";md5;" in sp else ""
    jar = sp.split(";")[0]
    if not md5:
        info = curl_jar(base + (jar[2:] if jar.startswith("./") else jar))
        md5 = info["md5"].lower() if info else ""
    d, n = absolutize(d, base)
    d["spider"] = sp if jar.startswith("http") else f"{base}{jar[2:] if jar.startswith('./') else jar};md5;{md5}"
    d["spider"], hosted = host_spider(d["spider"], "fty")
    txt = json.dumps(d, ensure_ascii=False, indent=1)
    old = open(LL_OUT, encoding="utf-8").read() if os.path.exists(LL_OUT) else ""
    changed = txt != old
    if changed:
        os.makedirs(os.path.dirname(LL_OUT), exist_ok=True)
        with open(LL_OUT, "w", encoding="utf-8") as f:
            f.write(txt)
    return {"ok": True, "sites": len(d.get("sites") or []), "lives": len(d.get("lives") or []),
            "absolutized": n, "changed": changed, "hosted": hosted, "note": ""}


def sync_hosted(upstream, out_path, jar_key, assets=None):
    """宝盒 / 小马：抓上游配置 -> 把 spider 换成 jsd 托管 jar -> 写托管快照
    assets=(旧前缀, 新前缀)：把配置文本里的外链前缀改写成 jsd 托管副本，并剔除死掉的站点级 jar"""
    code, raw, eff, sec = curl_body(upstream, 30, 3)
    if code != 200 or not raw:
        return {"ok": False, "note": f"上游不可达 http={code}"}
    try:
        d = json.loads(clean_json(raw.decode("utf-8", "ignore")))
    except Exception as e:
        return {"ok": False, "note": f"上游解析失败 {str(e)[:40]}"}
    d["spider"], hosted = host_spider(d.get("spider"), jar_key)
    if assets:
        old_p, new_p = assets
        for s in d.get("sites") or []:
            if isinstance(s, dict) and isinstance(s.get("jar"), str) and "indevs.in/" in s["jar"]:
                s.pop("jar")  # vip.bhh.indevs.in 已不可达，去掉站点级 jar 走主 jar 的 csp_Douban
        txt = json.dumps(d, ensure_ascii=False, indent=1).replace(old_p, new_p)
        # jsDelivr 对 .jar 返回 403，站点级 jar 用改名的 .txt 托管
        txt = txt.replace("baohe_assets/pro/jar/xbpq.jar", "baohe_assets/pro/jar/xbpq.txt")
    else:
        txt = json.dumps(d, ensure_ascii=False, indent=1)
    old = open(out_path, encoding="utf-8").read() if os.path.exists(out_path) else ""
    changed = txt != old
    if changed:
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
        with open(out_path, "w", encoding="utf-8") as f:
            f.write(txt)
    return {"ok": True, "sites": len(d.get("sites") or []), "lives": len(d.get("lives") or []),
            "changed": changed, "hosted": hosted, "note": ""}


def main():
    idx = json.load(open(IDX, encoding="utf-8"))
    prev = {}
    if os.path.exists(STATUS):
        try:
            prev = {x["name"]: x for x in json.load(open(STATUS, encoding="utf-8")).get("sources", [])}
        except Exception:
            prev = {}

    changed = False
    report = []

    for e in idx.get("urls", []):
        name, url = e.get("name", ""), e.get("url", "")
        item = {"name": name, "url": url, "status": "ok"}
        try:
            code, raw, eff, sec = curl_body(url, 25, 3)
            if code != 200 or not raw:
                item["status"] = f"http_{code}"
            else:
                try:
                    d = json.loads(clean_json(raw.decode("utf-8", "ignore")))
                except Exception:
                    d = None
                if d is None:
                    item["status"] = "parse_fail"
                elif "urls" in d:
                    item.update({"status": "multi", "sub": len(d["urls"])})
                else:
                    items = d.get("sites") or d.get("list") or []
                    lives = d.get("lives") or d.get("liveList") or []
                    item.update({"sites": len(items), "lives": len(lives), "sec": round(sec, 2)})
                    sp = (d.get("spider") or "").strip()
                    if sp.startswith("http"):
                        jar = sp.split(";")[0]
                        want = sp.split(";md5;")[1].split(";")[0].strip().upper() if ";md5;" in sp else ""
                        ji = curl_jar(jar, 40)
                        if ji:
                            item["jar_kb"] = round(ji["size"] / 1024)
                            item["jar_sec"] = round(ji["sec"], 2)
                            item["jar_complete"] = ji["complete"]
                            if want and ji["complete"]:
                                item["md5"] = "ok" if ji["md5"] == want else "mismatch"
                            if ji["http"] != 200:
                                item["jar_state"] = f"http_{ji['http']}"
                            elif not ji["zip"]:
                                item["jar_state"] = "not_zip"
                            elif not ji["complete"]:
                                item["jar_state"] = "partial"
                            elif want and ji["md5"] != want:
                                item["jar_state"] = "md5_mismatch"
                                item["status"] = "md5_mismatch"
                            else:
                                item["jar_state"] = "ok"
                        else:
                            # GitHub runner 在境外，部分国内 CDN 会超时；仅记录，不判异常
                            item["jar_state"] = "unreachable"
                    else:
                        item["status"] = "relative_spider"
                    if prev.get(name, {}).get("sites") and len(items) < prev[name]["sites"] * 0.6:
                        item["note"] = f"站点数骤降 {prev[name]['sites']}→{len(items)}"
                        item["status"] = "sites_drop"
                    # 301/302 自愈：真实跳转后的最终地址与配置不一致 -> 采用最终地址
                    if eff and eff.startswith("http") and norm_url(eff) != norm_url(url) \
                            and item["status"] in ("ok", "relative_spider", "sites_drop"):
                        e["url"] = eff
                        item["url"] = eff
                        item["redirected"] = True
                        changed = True
        except Exception as ex:
            item["status"] = "error"
            item["error"] = str(ex)[:120]
        report.append(item)

    # 同步 index-lite.json 的 URL（按名称对齐）
    if changed and os.path.exists(LITE):
        m = {e["name"]: e["url"] for e in idx["urls"]}
        lite = json.load(open(LITE, encoding="utf-8"))
        for e in lite.get("urls", []):
            if e["name"] in m and e["url"] != m[e["name"]]:
                e["url"] = m[e["name"]]
        with open(LITE, "w", encoding="utf-8") as f:
            json.dump(lite, f, ensure_ascii=False, indent=2); f.write("\n")

    if changed:
        with open(IDX, "w", encoding="utf-8") as f:
            json.dump(idx, f, ensure_ascii=False, indent=2); f.write("\n")
        # 镜像：jsDelivr 对 branch 文件有 12h 缓存，换新文件名可立即生效
        for fn in ("index-v2.json", "index-v3.json"):
            with open(os.path.join(ROOT, fn), "w", encoding="utf-8") as f:
                json.dump(idx, f, ensure_ascii=False, indent=2); f.write("\n")

    ll = sync_liuliu()
    bh = sync_hosted(BH_UPSTREAM, BH_OUT, "vox", assets=(BH_ASSETS_UP, BH_ASSETS_URL))
    xm = sync_hosted(XM_UPSTREAM, XM_OUT, "xm")
    ct = sync_hosted(CT_UPSTREAM, CT_OUT, None)  # 1.67MB > jsd.onmicrosoft.cn 的 1MB 上限，jar 留原址
    lao = sync_hosted(LAO_UPSTREAM, LAO_OUT, "lao")
    if any(x.get("changed") for x in (ll, bh, xm, ct, lao)):
        changed = True

    bj = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8)))
    ok = sum(1 for x in report if x["status"] in OK_STATUS)
    dirty = (changed or ok < len(report)
             or any(not x.get("ok") for x in (ll, bh, xm, ct, lao)))
    out = {"updated_at": bj.strftime("%Y-%m-%d %H:%M:%S +08"), "changed": changed,
           "liuliu": ll, "baohe": bh, "xiaoma": xm, "citong": ct, "lao": lao, "sources": report}
    with open(STATUS, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2); f.write("\n")

    print(f"SYNC_DIRTY {1 if dirty else 0}")
    print(f"[sync] {ok}/{len(report)} sources ok | changed={changed} | liuliu={ll}")
    for x in report:
        print("  -", x["name"], x["status"], x.get("sites", ""), x.get("lives", ""),
              x.get("jar_state", ""), x.get("note", ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
