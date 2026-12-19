# -*- coding: utf-8 -*-
"""A股估值底日报：拉腾讯行情 -> 计算溢价 -> 输出 HTML 表格并邮件发送。

锚定价三级来源：坚果云 WebDAV -> GitHub/jsDelivr（公开无密码）-> 内置字典。
股票池：拿到云端 anchors.json 时**只认它**（增删都以云端名单为准）；全部失败才用内置字典。
名称：云端的 name -> 内置字典 -> 腾讯行情返回的名称。
所有来源都失败时也照发，绝不编造；报告底部会写明实际用的哪份锚定价。
溢价 = 现价/锚定价 - 1。
"""
import urllib.request as U
import os, sys, json, smtplib, ssl, base64
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.header import Header
from email.utils import formatdate
from datetime import datetime

# 内置兜底字典（2026-12-12 版，67 只）——只有云端和 GitHub 都拉不到时才用它
A = {"000333.SZ": ["美的集团", 59.19], "000429.SZ": ["粤高速Ａ", 7.24], "000538.SZ": ["云南白药", 46.35], "000568.SZ": ["泸州老窖", 68.0], "000596.SZ": ["古井贡酒", 74.8], "000807.SZ": ["云铝股份", 12.45], "002001.SZ": ["新和成", 16.31], "002050.SZ": ["三花智控", 18.49], "002128.SZ": ["电投能源", 16.85], "002415.SZ": ["海康威视", 32.34], "002595.SZ": ["豪迈科技", 28.48], "002690.SZ": ["美亚光电", 13.78], "002833.SZ": ["弘亚数控", 14.62], "002867.SZ": ["周大生", 10.08], "002884.SZ": ["凌霄泵业", 9.26], "300628.SZ": ["亿联网络", 32.83], "300760.SZ": ["迈瑞医疗", 137.7], "300866.SZ": ["安克创新", 89.18], "600018.SH": ["上港集团", 4.82], "600036.SH": ["招商银行", 35.21], "600066.SH": ["宇通客车", 23.66], "600377.SH": ["宁沪高速", 10.14], "600426.SH": ["华鲁恒升", 14.39], "600406.SH": ["国电南瑞", 16.31], "600461.SH": ["洪城环境", 7.99], "600585.SH": ["海螺水泥", 16.68], "600660.SH": ["福耀玻璃", 38.53], "600690.SH": ["海尔智家", 19.16], "600741.SH": ["华域汽车", 14.79], "600795.SH": ["国电电力", 2.29], "600809.SH": ["山西汾酒", 93.9], "600874.SH": ["创业环保", 5.4], "600885.SH": ["宏发股份", 20.45], "600887.SH": ["伊利股份", 23.07], "600900.SH": ["长江电力", 20.2], "600901.SH": ["XD江苏金", 3.42], "600919.SH": ["江苏银行", 7.36], "600938.SH": ["中国海油", 21.68], "600941.SH": ["中国移动", 70.55], "600989.SH": ["宝丰能源", 20.31], "601006.SH": ["大秦铁路", 4.6], "601018.SH": ["宁波港", 3.17], "601088.SH": ["中国神华", 18.9], "601225.SH": ["陕西煤业", 12.59], "601288.SH": ["农业银行", 3.51], "601298.SH": ["青岛港", 6.87], "601318.SH": ["中国平安", 43.85], "601398.SH": ["工商银行", 5.2], "601598.SH": ["中国外运", 4.37], "601919.SH": ["中远海控", 11.55], "601816.SH": ["京沪高铁", 4.6], "601857.SH": ["中国石油", 6.17], "601899.SH": ["紫金矿业", 25.98], "601939.SH": ["建设银行", 7.6], "601985.SH": ["中国核电", 6.6], "603195.SH": ["公牛集团", 33.42], "603288.SH": ["海天味业", 32.0], "603298.SH": ["杭叉集团", 13.9], "603338.SH": ["浙江鼎力", 44.62], "603565.SH": ["中谷物流", 7.54], "603871.SH": ["嘉友国际", 8.7], "605090.SH": ["九丰能源", 24.69], "688625.SH": ["呈和科技", 17.86], "00728.HK": ["中国电信", 2.44], "00883.HK": ["中国海洋石油", 12.14], "01811.HK": ["中广核新能源", 1.72], "09988.HK": ["阿里巴巴-W", 79.62]}

OUT = os.environ.get("OUT_DIR", "/workspace/估值底日报")

# 凭据多路径：环境变量 MAILCFG_DIR（本地测试用）-> /workspace -> /root
_CFGD = os.environ.get("MAILCFG_DIR", "")


def _cfg_candidates(name):
    out = []
    if _CFGD:
        out.append(os.path.join(_CFGD, name))
    out += ["/workspace/.mailcfg/" + name, "/root/.mailcfg/" + name]
    return out


def _load_cfg(name):
    for p in _cfg_candidates(name):
        if os.path.exists(p):
            try:
                d = json.load(open(p, encoding="utf-8"))
                if d.get("user") and d.get("pass"):
                    return d
            except Exception:
                continue
    return None


# ---------------- 锚定价来源（按顺序尝试）----------------
ANCHOR_SOURCES = [
    {"name": "坚果云", "url": "https://dav.jianguoyun.com/dav/Stock/anchors.json", "auth": "nutstore"},
    {"name": "GitHub/jsDelivr", "url": "https://cdn.jsdelivr.net/gh/wjidjiankang/stock@main/anchors.json", "auth": ""},
]


def _http_get(url, user="", pwd=""):
    req = U.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    if user and pwd:
        tok = base64.b64encode(("%s:%s" % (user, pwd)).encode()).decode()
        req.add_header("Authorization", "Basic " + tok)
    return U.urlopen(req, timeout=25).read()


def _pick_price(v):
    """从一个值里取出价格。兼容 数字 / [名称, 价格] / {"anchor":..} 等写法。"""
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        try:
            return float(v)
        except Exception:
            return None
    if isinstance(v, (list, tuple)):
        for x in reversed(v):
            p = _pick_price(x)
            if p is not None:
                return p
        return None
    if isinstance(v, dict):
        for k in ("anchor", "price", "fair", "value", "v"):
            if k in v:
                return _pick_price(v[k])
    return None


def parse_anchors(obj):
    """把 anchors.json 解析成 {CODE: {"price": float, "name": str}}。兼容裸字典 / 带包裹键 / 列表三种形态。"""
    if isinstance(obj, dict):
        for wrap in ("anchors", "data", "stocks", "items", "list"):
            if wrap in obj and isinstance(obj[wrap], (dict, list)):
                return parse_anchors(obj[wrap])
        out = {}
        for k, v in obj.items():
            if not isinstance(k, str):
                continue
            p = _pick_price(v)
            if p and p > 0:
                nm = ""
                if isinstance(v, (list, tuple)) and v and isinstance(v[0], str):
                    nm = v[0]
                elif isinstance(v, dict):
                    nm = str(v.get("name") or "")
                out[k.strip().upper()] = {"price": p, "name": nm}
        return out
    if isinstance(obj, list):
        out = {}
        for it in obj:
            if not isinstance(it, dict):
                continue
            code = it.get("code") or it.get("symbol") or it.get("ts_code")
            if not code:
                continue
            p = _pick_price(it)
            if p and p > 0:
                out[str(code).strip().upper()] = {"price": p,
                                                  "name": str(it.get("name") or "")}
        return out
    return {}


def load_anchors():
    """按顺序尝试各来源。返回 (items 字典 或 None, 来源说明)。任何异常都不抛出。"""
    nscfg = _load_cfg("nutstore.json")
    errs = []
    for src in ANCHOR_SOURCES:
        url = src["url"]
        user = pwd = ""
        if src.get("auth") == "nutstore":
            if not nscfg:
                errs.append("%s 跳过（未配置凭据）" % src["name"])
                continue
            user, pwd = nscfg["user"], nscfg["pass"]
        try:
            raw = _http_get(url, user, pwd)
            obj = json.loads(raw.decode("utf-8-sig", "ignore"))
            m = parse_anchors(obj)
            if not m:
                raise ValueError("解析后无有效条目")
            upd = ""
            if isinstance(obj, dict):
                for k in ("updated", "update", "date", "as_of"):
                    if obj.get(k):
                        upd = str(obj[k])
                        break
            label = "%s anchors.json" % src["name"] + ("（更新 %s）" % upd if upd else "")
            return m, label
        except Exception as e:
            errs.append("%s 读取失败 %s: %s" % (src["name"], type(e).__name__, e))
    print("锚定价源全部不可用：" + "；".join(errs))
    return None, "内置锚定价（%d 只）" % len(A)


def fetch(anchors=None):
    anchors = anchors or {}
    if anchors:
        # 有云端名单就只认云端：新增的会进来，剔除的会消失
        codes = list(anchors.keys())
        pool_src = "云端名单 %d 只" % len(anchors)
    else:
        codes = list(A.keys())
        pool_src = "内置名单 %d 只" % len(A)
    print("POOL: %s" % pool_src)
    sym2code = {}
    for c in codes:
        if "." not in c:
            continue
        num, suf = c.split(".", 1)
        sym2code[suf.lower() + num] = c
    syms = list(sym2code)
    q = {}
    for i in range(0, len(syms), 40):
        b = syms[i:i + 40]
        req = U.Request("http://qt.gtimg.cn/q=" + ",".join(b),
                        headers={"User-Agent": "Mozilla/5.0", "Referer": "http://gu.qq.com/"})
        raw = U.urlopen(req, timeout=25).read().decode("gbk", "ignore")
        for ln in raw.split(";"):
            ln = ln.strip()
            if not ln.startswith("v_") or '="' not in ln:
                continue
            key = ln[2:ln.index("=")].lower()
            f = ln[ln.index('="') + 2:].rstrip('"').split("~")
            if len(f) > 30:
                try:
                    p = float(f[3])
                except Exception:
                    continue
                qn = f[1].replace(" ", "").replace("\u3000", "").strip()
                q[key] = (p, f[30], qn)
    rows, miss, tms, used = [], [], [], 0
    for s, c in sym2code.items():
        if s in q:
            p, tm, qn = q[s]
            if c in anchors:
                anc = anchors[c]["price"]
                nm = anchors[c].get("name") or (A.get(c) or [None])[0] or qn
                used += 1
            else:
                anc = (A.get(c) or [None, None])[1]
                nm = (A.get(c) or [None])[0] or qn
            if not anc or anc <= 0:
                miss.append(c)
                continue
            tms.append(tm)
            rows.append((c, nm, p, anc, p / anc - 1))
        else:
            miss.append(c)
    rows.sort(key=lambda r: r[4])
    stamp = max(tms) if tms else "-"
    return rows, miss, stamp, used


def nice_stamp(t):
    if len(t) >= 14 and t.isdigit():
        return "%s-%s-%s %s:%s" % (t[0:4], t[4:6], t[6:8], t[8:10], t[10:12])
    return t


def build_html(rows, miss, stamp, src="内置锚定价"):
    h = ['<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">',
         '<meta name="viewport" content="width=device-width,initial-scale=1">',
         '<title>A股估值底日报 %s</title>' % stamp,
         '<style>body{font-family:-apple-system,"Microsoft YaHei",Arial,sans-serif;'
         'margin:0;padding:16px;background:#fff;color:#222}'
         'h1{font-size:20px;margin:0 0 6px}.meta{color:#667;font-size:13px;margin-bottom:14px}'
         'table{border-collapse:collapse;font-size:13px;margin-top:16px;width:100%;max-width:720px}'
         'th,td{border:1px solid #e2e2e2;padding:6px 10px}th{background:#f5f6f8;text-align:left}'
         'td.n{text-align:right;font-variant-numeric:tabular-nums}'
         '.note{color:#889;font-size:12px;margin-top:12px}</style></head><body>',
         '<h1>A股估值底日报</h1>',
         '<div class="meta">共 %d 只 · 行情时间 %s · 按现价溢价升序，越靠上越接近十年估值底</div>'
         % (len(rows), nice_stamp(stamp)),
         '<table><thead><tr><th>code</th><th>名称</th><th>现价</th><th>price</th><th>溢价</th></tr></thead><tbody>']
    for c, nm, p, a, g in rows:
        pct = g * 100
        col = "#c0392b" if pct >= 50 else ("#1e8e3e" if pct < 15 else "#333")
        h.append('<tr><td>%s</td><td>%s</td><td class="n">%.2f</td><td class="n">%.2f</td>'
                 '<td class="n" style="color:%s">%.1f%%</td></tr>' % (c, nm, p, a, col, pct))
    h.append('</tbody></table>')
    if miss:
        h.append('<p class="note">取价失败：%s</p>' % ", ".join(miss))
    h.append('<p class="note">锚定价来源：%s · 溢价 = 现价/price-1</p>' % src)
    h.append('<p class="note">生成于 %s · 行情源 腾讯财经 qt.gtimg.cn</p>'
             % datetime.now().strftime("%Y-%m-%d %H:%M"))
    h.append('</body></html>')
    return "\n".join(h)


def send_mail(subject, html):
    """用 QQ 邮箱 SMTP 发 HTML 邮件（纯表格，无图片）。凭据读 mail.json。"""
    cfg = _load_cfg("mail.json")
    if not cfg:
        print("MAIL_SKIP: 未找到凭据文件，查找过 %s" % ", ".join(_cfg_candidates("mail.json")))
        return False
    msg = MIMEMultipart("alternative")
    msg["Subject"] = Header(subject, "utf-8")
    msg["From"] = "%s <%s>" % (Header("估值底日报", "utf-8").encode(), cfg["user"])
    msg["To"] = cfg["to"]
    msg["Date"] = formatdate(localtime=True)
    msg.attach(MIMEText(html, "html", "utf-8"))
    try:
        ctx = ssl.create_default_context()
        s = smtplib.SMTP_SSL(cfg["smtp_host"], cfg["smtp_port"], timeout=30, context=ctx)
        s.ehlo()
        s.login(cfg["user"], cfg["pass"])
        s.sendmail(cfg["user"], [cfg["to"]], msg.as_string())
        s.quit()
        print("MAIL_OK -> %s" % cfg["to"])
        return True
    except Exception as e:
        print("MAIL_FAIL: %s %s" % (type(e).__name__, e))
        return False


def main():
    os.makedirs(OUT, exist_ok=True)
    anchors, src = load_anchors()
    print("ANCHOR: %s" % src)
    if anchors:
        print("ANCHOR_HIT: %d 只锚定价来自云端" % len(anchors))
    else:
        print("ANCHOR_FALLBACK: 使用内置锚定价")
    try:
        rows, miss, stamp, used = fetch(anchors)
    except Exception as e:
        print("FETCH_FAIL: %s" % e)
        return 2
    if not rows:
        print("FETCH_FAIL: 无任何行情返回")
        return 2
    if anchors:
        print("ANCHOR_USED: %d 只实际采用云端锚定价" % used)
    day = stamp[:8] if len(stamp) >= 8 and stamp[:8].isdigit() else datetime.now().strftime("%Y%m%d")
    html = os.path.join(OUT, "report_%s.html" % day)
    page = build_html(rows, miss, stamp, src)
    open(html, "w", encoding="utf-8").write(page)
    print("OK %d 只，行情时间 %s" % (len(rows), stamp))
    print("HTML: %s" % html)
    if miss:
        print("取价失败： " + ", ".join(miss))
    top = rows[:5]
    print("最接近底部：" + "、".join("%s %.1f%%" % (r[1], r[4] * 100) for r in top))
    if os.environ.get("NO_MAIL") == "1":
        print("MAIL_SKIP: NO_MAIL=1（测试模式，不发信）")
        return 0
    send_mail("估值底日报 %s（%d 只）" % (datetime.now().strftime("%Y-%m-%d"), len(rows)), page)
    return 0


if __name__ == "__main__":
    sys.exit(main())
