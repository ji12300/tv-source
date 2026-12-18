# -*- coding: utf-8 -*-
"""影视仓源自动巡检与自愈
- 逐个请求 index.json 里的源，解析站点/直播数
- 302/301 永久跳转 -> 自动把 index.json 里的地址改成最终地址（如盒子迷加斜杠）
- 校验 spider 的 jar 是否可下载、md5 是否匹配
- 六六（相对路径源）-> 从上游 raw.liucn.cc 重新生成绝对化快照 sources/liuliu.json
- 输出 status.json 供查看；有变化才改文件（无变化不会产生提交）
仅用标准库 + 系统 curl，可直接在 GitHub Actions 运行。
"""
import json, re, os, sys, subprocess, hashlib, tempfile, datetime, urllib.parse

UA = "okhttp/3.12.0"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
IDX = os.path.join(ROOT, "index.json")
LITE = os.path.join(ROOT, "index-lite.json")
STATUS = os.path.join(ROOT, "status.json")
LL_UPSTREAM = "https://raw.liucn.cc/box/m.json"
LL_OUT = os.path.join(ROOT, "sources", "liuliu.json")


def idna_url(u):
    p = urllib.parse.urlsplit(u)
    h = p.hostname or ""
    try:
        h = h.encode("idna").decode()
    except Exception:
        pass
    port = f":{p.port}" if p.port else ""
    return urllib.parse.urlunsplit((p.scheme, h + port,
                                    urllib.parse.quote(p.path, safe="/%:"),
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
    path = urllib.parse.unquote(p.path)
    return urllib.parse.urlunsplit((p.scheme.lower(), h.lower(), path, p.query, ""))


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


def curl_download_md5(url, timeout=35):
    tmp = tempfile.mktemp(suffix=".jar")
    cmd = ["curl", "-sS", "-m", str(timeout), "-A", UA, "-g", "-L", "--max-redirs", "5",
           "-o", tmp, "-w", "%{http_code} %{size_download} %{time_total}", idna_url(url)]
    r = subprocess.run(cmd, capture_output=True)
    try:
        m = re.search(r"(\d+)\s+(\d+)\s+([\d.]+)", r.stdout.decode("utf-8", "ignore"))
        if not m:
            return None
        code, size, sec = int(m.group(1)), int(m.group(2)), float(m.group(3))
        b = open(tmp, "rb").read()
        os.remove(tmp)
        return {"http": code, "size": size, "sec": sec,
                "zip": b[:2] == b"PK", "md5": hashlib.md5(b).hexdigest().upper()}
    except Exception:
        try:
            os.remove(tmp)
        except OSError:
            pass
        return None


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
    md5 = ""
    if ";md5;" in sp:
        md5 = sp.split(";md5;")[1].strip()
    if not md5:
        jar = sp.split(";")[0]
        if jar.startswith("./"):
            jar = jar[2:]
        info = curl_download_md5(base + jar)
        md5 = info["md5"].lower() if info else ""
    d, n = absolutize(d, base)
    jar = sp.split(";")[0]
    if jar.startswith("http"):
        d["spider"] = sp
    else:
        d["spider"] = f"{base}{jar[2:] if jar.startswith('./') else jar};md5;{md5}"
    txt = json.dumps(d, ensure_ascii=False, indent=1)
    old = open(LL_OUT, encoding="utf-8").read() if os.path.exists(LL_OUT) else ""
    changed = txt != old
    if changed:
        os.makedirs(os.path.dirname(LL_OUT), exist_ok=True)
        with open(LL_OUT, "w", encoding="utf-8") as f:
            f.write(txt)
    return {"ok": True, "sites": len(d.get("sites") or []), "lives": len(d.get("lives") or []),
            "absolutized": n, "changed": changed, "note": ""}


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
            if code == 200 and raw:
                txt = raw.decode("utf-8", "ignore")
                try:
                    d = json.loads(clean_json(txt))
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
                        ji = curl_download_md5(jar, 35)
                        if ji:
                            item["jar_kb"] = round(ji["size"] / 1024)
                            item["jar_sec"] = round(ji["sec"], 2)
                            item["jar_zip"] = ji["zip"]
                            if want:
                                item["md5"] = "ok" if ji["md5"] == want else "mismatch"
                                if ji["md5"] != want:
                                    item["status"] = "md5_mismatch"
                            if ji["http"] != 200 or not ji["zip"]:
                                item["status"] = "jar_bad"
                        else:
                            item["status"] = "jar_unreachable"
                    else:
                        item["status"] = "relative_spider"
                    if prev.get(name, {}).get("sites"):
                        old = prev[name]["sites"]
                        if len(items) < old * 0.6:
                            item["note"] = f"站点数骤降 {old}→{len(items)}"
                # 301/302 自愈：永久跳转的最终地址与配置不一致 -> 采用最终地址
                if eff and eff.startswith("http") and norm_url(eff) != norm_url(url) and item["status"] in ("ok", "relative_spider"):
                    e["url"] = eff
                    item["url"] = eff
                    item["redirected"] = True
                    changed = True
            else:
                item["status"] = f"http_{code}"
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

    ll = sync_liuliu()
    if ll.get("changed"):
        changed = True

    bj = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8)))
    out = {"updated_at": bj.strftime("%Y-%m-%d %H:%M:%S +08"), "changed": changed,
           "liuliu": ll, "sources": report}
    with open(STATUS, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2); f.write("\n")

    ok = sum(1 for x in report if x["status"] in ("ok", "multi"))
    # 是否需要提交 status.json：有配置改动，或出现异常源
    dirty = changed or ok < len(report)
    print(f"SYNC_DIRTY {1 if dirty else 0}")
    print(f"[sync] {ok}/{len(report)} sources ok | changed={changed} | liuliu={ll}")
    for x in report:
        print("  -", x["name"], x["status"], x.get("sites", ""), x.get("lives", ""), x.get("note", ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
