"""网页版导出：把「原动态」列表渲染成一个自包含的 HTML 文件（不联网、不读全局）。

数据与渲染器同文件：导出时把帖子序列化成 JSON 嵌进页面（`<script type="application/json">`，
`<` 转义成 <，正文永不逃出数据区），客户端 JS 分块渲染（首屏立即出现，长列表滚动
不卡），并据此做**搜索**与**深色模式**——服务端静态化+客户端动态化的分工不变，仍是
file:// 双击即开的单文件。

模板与渲染器同文件——class/占位符必须与渲染结构同步改，分开放会漏。
"""
import html
import json
import re
from urllib.parse import unquote

import util.RedownloadUtil as Redownload
import util.ToolsUtil as Tools


def split_head_body(content):
    """内容 → (作者前缀, 分隔符, 正文)。分隔符取**第一个**「：」或 `||`，谁先到算谁。

    转发说说有两代写法：`本人 转发： 原po名 ： 原文` 与 `本人 转发说说 || 原po名 ： 原文`。
    只按「：」切会把后者的原po**昵称**并进作者前缀，昵称的蓝色与悬停气泡全丢（真库 37 行）；
    `||` 是库里的内部接线，不显示。
    """
    text = str(content or "")
    i_colon = text.find("：")
    i_bar = text.find("||")
    if i_bar != -1 and (i_colon == -1 or i_bar < i_colon):
        return text[:i_bar], "||", text[i_bar + 2:]
    return text.partition("：")


def post_category(content, pictures=""):
    """网页版的大类标签：转发 / 相册 / 图片 / 说说（互斥，顺序即优先级）。

    「转发」只在**作者前缀**里找——正文提到「转发」两个字的普通说说不该被误分。
    「相册」看整串：相册动态没有冒号，整串就是作者前缀。
    """
    text = str(content or "")
    if "转发" in split_head_body(text)[0]:
        return "转发"
    if "的相册" in text:
        return "相册"
    if any(url.startswith("http") for url in str(pictures or "").split(",")):
        return "图片"
    return "说说"


# 标签页顺序；空档不渲染，省得点开什么都没有
CATEGORY_TABS = ["all", "说说", "图片", "相册", "转发"]


def render_html(posts, output_file, uin, nickname="", pic_dir=None, friends=None):
    """把「原动态」列表渲染成网页版（数据 → JSON 嵌入，客户端分块渲染）。

    posts: [{"time","content","pictures","interactors":[{name,qq,time,action,kind}],"comments":[...]}]
    互动人按 kind 分两框（点赞 / 评论·回复），内并列 N 张小框，不再「每条互动各带一个
    .comments」刷屏。

    pic_dir 给了就**优先本地**：按 URL 指纹算文件名，命中则写相对路径 `pic/xxx.jpg`，没命中
    才回落远程 CDN。本地图是原图、也不依赖会过期的签名，故正常路径（先跑 RedownloadUtil
    落盘）下这里全部走本地。
    """
    nameless_avatar = (
        "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' "
        "width='48' height='48'%3E%3Crect width='48' height='48' "
        "fill='%23dfe3ea'/%3E%3C/svg%3E"
    )

    def local(name, url, fallback=None):
        return Redownload.local_first(pic_dir, name, url, fallback)

    def avatar_url_of(u):
        if not uin:
            return nameless_avatar
        # uin 来自抓取数据，进 src 属性必须转义（与 data-u 同标准）
        return html.escape(local(*Redownload.avatar(u)), quote=True)

    my_avatar = avatar_url_of(uin)

    def face_html(u):
        """互动人头像 <img>；uin 拿不到时（墙外存量行）用灰底占位，不能用本人头像冒充。"""
        if not u:
            return f'<img class="face" src="{nameless_avatar}" alt="">'
        return (f'<img class="face" src="{html.escape(local(*Redownload.avatar(u)), quote=True)}" '
                f'data-u="{html.escape(str(u), quote=True)}" alt="">')

    def em(text):
        """转义 + 表情图管线：escape → [em] 码 → <img>（本地优先）。

        quote=True：< > 也一并转义成 &lt; &gt;——它们是标签的另一半定界符，转义后任何裸串
        都拼不出完整标签（数据区「</script 不存在」的断言靠这道 + < 那道双保险）。"""
        out = html.escape(str(text), quote=True)
        out = re.sub(Redownload.EMOJI_TOKEN, Tools.replace_em_to_img, out)
        # 表情图也走「本地优先」：gtimg 那几张小 GIF 不下到本地，页面永远留着远程引用
        return _EMOJI_SRC.sub(
            lambda m: 'src="' + local(*Redownload.emoji(m.group(1))) + '"',
            out,
        )

    # 空间站内跳转链接只在 QQ 客户端可用，网页版挂着是死文本（相册卡片整串就是它）
    _INTERNAL_URL = re.compile(r"https?://user\.qzone\.qq\.com/\S+")
    # em() 的表情 <img> 回落远程 URL 时 src 里也是 http 串，(?<!=") 挡住属性值内的匹配
    _URL = re.compile(r'(?<!=")https?://\S+')
    _EMOJI_SRC = re.compile(r'src="(https?://qzonestyle\.gtimg\.cn/qzone/em/[^"]+)"')

    def link_label(url):
        """链接的展示文字：`站名` + `·` + 路径末段（去掉 query）。太长交给 CSS 省略。"""
        bare = re.sub(r"^https?://", "", url)
        bare = bare.split("?", 1)[0].rstrip("/")
        host, _, path = bare.partition("/")
        host = host.removeprefix("www.")
        tail = unquote(path.rsplit("/", 1)[-1]) if path else ""
        if len(tail) > 36:
            tail = tail[:36] + "…"
        return f"{host} · {tail}" if tail else host

    def with_links(escaped_text):
        """在**已转义**正文里把裸链接换成紧凑的 <a>。

        转义把 URL 里的 & 变成 &amp;，matcher 会带尾缀截到转义串，先 unescape 还原
        原始 URL 再 escape 放进 href/title，恰好抵消。调用方契约：text 已过 html.escape。"""
        def sub(match):
            url = html.unescape(match.group(0))
            return (f'<a class="link" href="{html.escape(url, quote=True)}" '
                    f'title="{html.escape(url, quote=True)}" '
                    f'target="_blank" rel="noopener noreferrer">'
                    f'{html.escape(link_label(url))}</a>')
        return _URL.sub(sub, escaped_text)

    def markup_content(body):
        """正文 → 渲染用 HTML。昵称哨兵在此换成 <i class="msg-name"> 并剥掉，绝不进 JSON。

        顺序（踩坑固定）：剥站内链接 → em()（转义+表情图）→ with_links。必须先 em 后
        with_links：反过来 <a> 会被二次转义、表情 http src 会被当裸链接再包一层。胶囊在
        **转义后**的文本上换：哨兵 U+E000~E002 在 html.escape 的转义表里，裸哨兵
        str.replace 永远落空（整页昵称样式曾因此全丢），必须用 Tools 的转义形正则。
        """
        markup = with_links(em(_INTERNAL_URL.sub("", str(body or "").strip())))
        return Tools._ESC_NAME_SPAN.sub(
            lambda m: f'<i class="msg-name" data-u="{html.escape(m.group(1) or "", quote=True)}">'
                      f'{m.group(2)}</i>',
            markup,
        )

    def pics_html(pictures):
        """图片列 → <figure class="imgs nN">（张数进类名：1/2 大图、3/4 二列、≥5 三列宫格），
        src 给缩略链、data-full 给原图/回落链供灯箱放大。无图返回空串（不留吃 margin 的空
        div——空 grid 会在正文和评论区之间顶出一条缝）。"""
        imgs = []
        # 归一化走 iter_pics，与下载器同一份实现——各写一遍就会有一边对不上文件名
        for _fp, img_url in Redownload.iter_pics(pictures):
            # 本地没有才回落 CDN，此时要缩略图（/s）：签名可能已过期，但外网看图总比空好
            thumb = img_url.replace("/m&ek=1&kp=1", "/s&ek=1&kp=1").replace("!/m/", "!/s/")
            full = local(*Redownload.photo(img_url), fallback=thumb)
            src = local(_fp + ".jpg", "") or thumb
            imgs.append(
                f'<img src="{html.escape(src, quote=True)}" '
                f'data-full="{html.escape(full, quote=True)}" alt="图片" loading="lazy" decoding="async">'
            )
        if not imgs:
            return ""
        n = len(imgs)
        cls = "imgs" + ("9" if n >= 5 else str(min(n, 4)))
        return f'<figure class="imgs {cls}">' + "".join(imgs) + "</figure>"

    data = []
    category_counts = {key: 0 for key in CATEGORY_TABS}
    category_counts["all"] = len(posts)
    shown_name = str(nickname or "")
    for p in posts:
        time_str = str(p["time"] or "").strip()
        if not time_str:
            continue
        author, sep, body = split_head_body(p["content"])
        # 相册/转发卡片行没有「：」，整串落进 author——里面的空间导航链接只在 qq 客户端
        # 有用，网页版挂着是死文本，剥掉（库与 Excel 不动，仅显示层）。
        author_name = _INTERNAL_URL.sub("", author).strip() or nickname or ""
        # 作者前缀本身也可能被服务端裹了哨兵（它也是 q_namecard），显示前剥掉
        shown_name = Tools.strip_names(author_name)
        message = markup_content(body)

        interactors = p.get("interactors", [])
        likes = [a for a in interactors if a.get("kind") == "like"]
        talks = [a for a in interactors if a.get("kind") != "like"]

        likes_items = []
        named = [a for a in likes if a.get("qq") or a.get("name")]
        unknown = len(likes) - len(named)
        for a in named:
            likes_items.append({
                "h": face_html(a.get("qq")),
                "n": str(a.get("name") or a.get("qq") or "?"),
                "u": str(a.get("qq") or ""),
                "t": str(a.get("time") or ""),
            })
        if unknown:
            # 源没给点赞人 uin 的行（真库 382 条）不逐条画「?」——那会在 208 个帖子上堆
            # 382 张灰头像，而「?」不含任何信息。塌成一张说明卡，计数留在标题里。
            likes_items.append({"h": face_html(""), "n": f"{unknown} 人（昵称未知）",
                                "u": "", "t": "", "anon": True})

        talk_items = []
        talkers = []  # 已出框的 uin，评论正文并进对应小框后不再重复出框
        for a in talks:
            # 已带评论正文的行，动作词「评论」是冗余——只有「有动作、没正文」的行才显示动作词。
            # 只按 uin 匹配：事件行与评论行的时间格式不同（有/无秒），拿时间当联接键永远配不上。
            # 一律按字符串比：存量库里有 int 型 uin（mobile 接口原样存的），直接 == 会永远落空，
            # 正文丢成动作词「评论」。
            target = str(a.get("qq") or "")
            body_c = next((c[1] for c in p.get("comments", [])
                           if len(c) >= 4 and c[3] and str(c[3]) == target), "")
            talk_items.append({
                "h": face_html(a.get("qq")),
                "n": em(a.get("name") or a.get("qq") or "?"),
                "u": target,
                "t": str(a.get("time") or ""),
                "m": em(body_c or a.get("action") or ""),
                "r": "",
            })
            talkers.append(target)
        for c in p.get("comments", []):
            if len(c) >= 4:
                c_time, c_content, c_nickname, c_uin = c[0], c[1], c[2], c[3]
                # 第 5 列（可选）：回复对象名。parse_comments 从留档「回复 X :」抓的，
                # 存量行没有该列 → c[4] 会越界，按长度取。
                c_reply_to = c[4] if len(c) >= 5 else None
                # 该评论人的事件行已并入 talk_items（同人），不再重复出小框
                if any(u == str(c_uin) for u in talkers):
                    continue
                talk_items.append({
                    "h": face_html(c_uin),
                    "n": em(c_nickname or c_uin or "?"),
                    "u": str(c_uin or ""),
                    "t": str(c_time or ""),
                    "m": em(c_content or ""),
                    "r": str(c_reply_to or ""),
                })

        category = post_category(p["content"], p["pictures"])
        category_counts[category] = category_counts.get(category, 0) + 1
        year, month = Tools.time_parts(time_str)
        # 作者头像：作者前缀以**导出者本人**昵称开头（「<昵称> 的相册 《..》」「<昵称> 转发说说」
        # 这类带后缀的前缀也算本人）→ 本人头像；别人的帖一律灰块（这是导出者本人的档案，
        # 头像统一只代表导出者，不猜好友的——避免张冠李戴）。
        nick = str(nickname or "")
        if nick and shown_name.startswith(nick) \
                and (len(shown_name) == len(nick) or shown_name[len(nick)] in " 的"):
            author_uin = str(uin)
        else:
            author_uin = ""
        data.append({
            "t": time_str,
            "d": Tools.date_part(time_str),
            "y": year, "mo": month,
            "c": category,
            "a": shown_name,
            "u": author_uin,
            "av": avatar_url_of(author_uin) if author_uin else nameless_avatar,
            "m": message,
            "pics": pics_html(p["pictures"]),
            "lk": likes_items,
            "tk": talk_items,
        })

    tabs = [{"k": key, "n": "全部" if key == "all" else key,
             "c": category_counts.get(key, 0)}
            for key in CATEGORY_TABS if key == "all" or category_counts.get(key)]

    payload = json.dumps(
        {"me": str(uin), "nick": shown_name, "av": my_avatar,
         "tabs": tabs, "posts": data},
        ensure_ascii=False, separators=(",", ":"))
    # 数据区里的 < 一律转义：文本内容已被 html.escape，这一个替换只可能命中 JSON 结构
    # 字符，双侧扫描（html 解析器按文本读、JS 按字符串读）都不把它当标签，数据永不变成
    # 可执行的 markup
    payload = payload.replace("<", "\\u003c")

    page = _page_html().replace("__DATA__", payload).replace(
        "__NICK__", html.escape(shown_name or str(uin), quote=False)).replace(
        "__AV__", html.escape(my_avatar, quote=True))
    with open(output_file, "w", encoding="utf-8") as f:
        f.write(page)


def _page_html():
    """页面外壳：CSS 变量主题（默认深色、可切浅色）+ 顶栏（搜索/分类/主题）+ 分块渲染 +
    灯箱 + 右轨日期导航。审美取自微信朋友圈（灰底白卡、蓝名作者、宫格图、灰底评论区）
    + 现代产品细节（毛玻璃吸顶、滚动条、selection、focus-visible）。__DATA__/__NICK__
    是导出时 str.replace 填的哨兵，绝不用 .format()（外壳里大段 CSS/JS 全是花括号）。"""
    return """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>__NICK__ 的空间 · 时光轴</title>
<link rel="icon" href="data:,">
<style>
/* 主题：CSS 变量，深色为默认（夜里翻档案不刺眼），可切浅色 */
:root{
  --bg:#0f1115; --card:#1c2028; --card-2:#232834;
  --line:#2a3040; --line-soft:#242a38;
  --text:#e8eaf0; --muted:#9aa3b2; --faint:#6b7382;
  --accent:#4f83c2; --accent-ink:#ffffff;
  --bubble:#000000; --scrim:rgba(8,10,14,.62);
  --shadow:0 1px 2px rgba(0,0,0,.35);
  --rail-w:56px; --scrollbar-w:max(0px,15px);
}
html[data-theme="light"]{
  --bg:#f2f3f7; --card:#ffffff; --card-2:#f3f5f9;
  --line:#e3e6ee; --line-soft:#eceff5;
  --text:#1d2330; --muted:#667085; --faint:#98a1b3;
  --accent:#0b62d6; --accent-ink:#ffffff;
  --bubble:#171a21; --scrim:rgba(28,32,42,.45);
  --shadow:0 1px 2px rgba(16,24,40,.06);
}
*{box-sizing:border-box}
html{background:var(--bg)}
body{
  margin:0; padding-right:calc(var(--rail-w) + var(--scrollbar-w));
  background:var(--bg); color:var(--text);
  font:15px/1.6 -apple-system,BlinkMacSystemFont,"PingFang SC","Hiragino Sans GB","Microsoft YaHei","Noto Sans CJK SC",sans-serif;
  -webkit-font-smoothing:antialiased; text-rendering:optimizeLegibility;
}
::selection{background:color-mix(in srgb,var(--accent) 30%,transparent)}
::-webkit-scrollbar{width:10px;height:10px}
::-webkit-scrollbar-thumb{background:color-mix(in srgb,var(--faint) 55%,transparent);border-radius:6px;border:2px solid transparent;background-clip:content-box}
button{font:inherit;color:inherit}
img{-webkit-user-drag:none}
:focus-visible{outline:2px solid var(--accent);outline-offset:2px;border-radius:6px}

/* 顶栏：毛玻璃吸顶 */
#top{
  position:sticky;top:0;z-index:50;
  display:flex;align-items:center;flex-wrap:wrap;
  /* 横跨全宽（无角落）；内部各行再对齐主栏 640px。行距不走均一 gap，而是显式分层：
     身份行 → 搜索 10px（.brand 的 row-gap）、搜索 → 分类 8px（这里 row-gap）、
     外圈 12px——间距规模 6 < 8 < 10 < 12 单调递增，块才收得住。
     行距必须写在这里：.toolbar 自己的 margin 会被下面 `#top > .toolbar` 的 margin:0 auto
     按优先级压掉（旧版的 margin-top:2px 就是这么变成死代码的）。
     底部比顶部少 2px：chips 是圆角胶囊，自带视觉留白，等距反而显得下坠 */
  gap:8px 0;
  padding:12px 16px 10px;
  background:color-mix(in srgb,var(--bg) 82%,transparent);
  -webkit-backdrop-filter:blur(14px) saturate(1.5);backdrop-filter:blur(14px) saturate(1.5);
  border-bottom:1px solid var(--line-soft);
}
#top > .brand, #top > .toolbar{
  width:100%;max-width:672px;margin:0 auto;
}
.brand{display:flex;align-items:center;gap:10px;font-weight:650;letter-spacing:.2px;width:100%}
.brand .spring{flex:1}
/* .srow 是「搜索框 + 匹配计数」容器：宽屏 display:contents 让两者仍是 .brand 的直接
   flex 项（与不包容器逐像素一致）；窄屏（见 ≤640 媒体查询）才整块下沉成第二行 */
.srow{display:contents}
/* 昵称超长时截断让位：min-width:0 才允许 flex 收缩，否则 nowrap 文本把右侧按钮挤出屏 */
.brand-t{font-size:15px;white-space:nowrap;min-width:0;overflow:hidden;text-overflow:ellipsis}
.brand #q{flex:1 1 160px;max-width:300px}
#qcount{white-space:nowrap}
#me-face{width:30px;height:30px;border-radius:50%;object-fit:cover;background:var(--card-2);box-shadow:var(--shadow);flex:none}
.brand .logo{width:30px;height:30px;border-radius:50%;background:linear-gradient(135deg,var(--accent),#8ab4f8);display:grid;place-items:center;color:#fff;font-size:14px;box-shadow:var(--shadow);flex:none}
.toolbar{display:flex;align-items:center;gap:10px;flex-wrap:wrap;width:100%}
#q{
  flex:1 1 200px;min-width:140px;max-width:340px;height:34px;padding:0 14px;
  border:1px solid var(--line);border-radius:999px;background:var(--card);color:var(--text);
  outline:none;transition:border-color .15s,box-shadow .15s;
}
#q::placeholder{color:var(--faint)}
#q:focus{border-color:var(--accent);box-shadow:0 0 0 3px color-mix(in srgb,var(--accent) 22%,transparent)}
#q:not(:placeholder-shown){border-color:var(--accent)}
#qcount{font-size:12.5px;color:var(--faint);white-space:nowrap;font-variant-numeric:tabular-nums}
#qcount.on{color:var(--accent);font-weight:600}
#cats{display:flex;gap:6px;flex-wrap:wrap}
#cats button{
  padding:6px 13px;border:1px solid var(--line);border-radius:999px;
  background:transparent;color:var(--muted);cursor:pointer;font-size:13.5px;
  transition:background .15s,color .15s,border-color .15s;
}
#cats button:hover{background:var(--card);color:var(--text)}
#cats button[aria-pressed="true"]{background:var(--accent);border-color:var(--accent);color:var(--accent-ink);font-weight:600}
#cats .n{opacity:.65;margin-left:4px;font-size:12px;font-variant-numeric:tabular-nums}
#theme{
  width:34px;height:34px;border:1px solid var(--line);border-radius:50%;
  background:transparent;cursor:pointer;font-size:15px;line-height:1;
  display:grid;place-items:center;transition:background .15s;
  flex:none;   /* 窄屏不许压缩：旧版被 flex 挤成椭圆、挤出屏（见 ≤640 媒体查询） */
}
/* 相册模式按钮：2x2 四小方框（激活时填充主题色）——同样 flex:none，压扁会让四格变形 */
#grid-mode{
  width:34px;height:34px;border:1px solid var(--line);border-radius:50%;
  background:transparent;cursor:pointer;
  display:grid;grid-template-columns:1fr 1fr;gap:3px;padding:9px;
  transition:background .15s,border-color .15s;
  flex:none;
}
#grid-mode i{background:var(--muted);border-radius:1.5px;transition:background .15s}
#grid-mode:hover{background:var(--card)}
#grid-mode:hover i{background:var(--text)}
#grid-mode.active{border-color:var(--accent)}
#grid-mode.active i{background:var(--accent)}
#theme:hover{background:var(--card)}

/* 首屏英雄区：头像 + 昵称 + 统计带，档案封面 */
#hero{max-width:640px;margin:34px auto 6px;padding:0 16px;text-align:center}
.hero-face{width:84px;height:84px;border-radius:50%;object-fit:cover;background:var(--card-2);
  box-shadow:0 0 0 4px var(--bg), 0 0 0 5px var(--line), 0 8px 28px var(--scrim)}
.hero-name{font-size:22px;font-weight:700;margin:14px 0 4px;letter-spacing:.3px}
.hero-stat{margin:0;color:var(--muted);font-size:13.5px}
.hero-stat b{color:var(--text);font-weight:650;font-variant-numeric:tabular-nums}
/* 时间线 */
#tl{max-width:640px;margin:26px auto 80px;padding:0 16px;position:relative}
#tl::before{content:"";position:absolute;left:33px;top:8px;bottom:0;width:2px;background:var(--line-soft);z-index:0}
.ym{display:flex;align-items:center;gap:10px;margin:26px 0 6px;color:var(--faint);font-size:13px;font-weight:600;letter-spacing:.5px;position:relative;z-index:1}
.ym::before{content:"";width:8px;height:8px;border-radius:50%;background:var(--accent);margin-left:24px;box-shadow:0 0 0 3px var(--bg)}
.ym::after{content:"";flex:1;height:1px;background:var(--line-soft)}
.post{
  position:relative;z-index:1;margin:14px 0;padding:16px 18px 14px 54px;
  background:var(--card);border:1px solid var(--line-soft);border-radius:14px;
  box-shadow:var(--shadow);content-visibility:auto;contain-intrinsic-size:auto 260px;
  transition:border-color .15s;
}
.post:hover{border-color:var(--line);box-shadow:0 3px 14px color-mix(in srgb,var(--scrim) 55%,transparent)}
.post::before{content:"";position:absolute;left:25px;top:26px;width:16px;height:16px;border-radius:50%;background:var(--bg);border:2px solid var(--faint)}
.post.me::before{border-color:var(--accent)}
.p-head{display:flex;align-items:center;gap:10px}
.p-face{width:40px;height:40px;border-radius:10px;object-fit:cover;background:var(--card-2);flex:none}
.p-who{min-width:0}
.p-name{font-weight:650;font-size:14.5px;cursor:copy;width:fit-content}
.p-name.mine{color:var(--accent)}
.p-time{color:var(--faint);font-size:12.5px;margin-top:1px;font-variant-numeric:tabular-nums}
.p-msg{margin:10px 0 0;overflow-wrap:anywhere;line-height:1.75}
.msg-name{color:var(--accent);cursor:copy;text-decoration:underline;text-underline-offset:3px;text-decoration-color:color-mix(in srgb,var(--accent) 45%,transparent);font-style:normal}
.msg-name:hover{text-decoration-color:var(--accent)}
/* 复制反馈：元素本身绿描边；QQ 气泡是**全局单例 tooltip**（JS 驱动，fixed 定位）——
   卡片 content-visibility:auto 会裁掉伪元素溢出，气泡必须挂在 body 上才出得来。 */
[data-copied]{outline:2px solid #2e9e5b;outline-offset:2px;border-radius:6px}
#tip{
  position:fixed;z-index:200;padding:3px 9px;border-radius:5px;
  background:var(--bubble);color:#fff;font-size:12px;font-weight:500;
  white-space:nowrap;pointer-events:none;opacity:0;
  transition:opacity .12s ease, transform .12s ease;
  transform:translateY(2px);
}
#tip.on{opacity:1;transform:none}
#tip.ok{background:#2e7d32}
/* 外链胶囊 */
.p-msg a.link{
  display:block;width:fit-content;max-width:min(100%,46ch);margin-top:6px;
  padding:3px 10px;border:1px solid var(--line);border-radius:8px;
  background:var(--card-2);color:var(--accent);font-size:13px;text-decoration:none;
  overflow:hidden;text-overflow:ellipsis;white-space:nowrap;
}
.p-msg a.link::after{content:" ↗";opacity:.6}
.p-msg a.link:hover{border-color:var(--accent)}

/* 宫格图：张数决定布局（1/2 大图、3/4 二列、≥5 三列） */
.imgs{display:grid;gap:6px;margin:12px 0 2px}
.imgs img{width:100%;height:100%;object-fit:cover;border-radius:10px;background:var(--card-2);cursor:zoom-in;display:block}
.imgs1{grid-template-columns:minmax(0,280px)}
.imgs1 img{aspect-ratio:4/3}
.imgs2{grid-template-columns:repeat(2,1fr)}
.imgs2 img{aspect-ratio:1}
.imgs3{grid-template-columns:repeat(2,1fr)}
.imgs3 img{aspect-ratio:1}
.imgs4{grid-template-columns:repeat(2,1fr)}
.imgs4 img{aspect-ratio:1}
.imgs9{grid-template-columns:repeat(3,1fr)}
.imgs9 img{aspect-ratio:1}

/* 互动区（点赞/评论）：朋友圈式灰底 */
.box{margin-top:12px}
.box-title{font-size:12.5px;color:var(--faint);margin:0 2px 6px}
.likes{display:flex;flex-wrap:wrap;align-items:center;gap:6px 4px;padding:8px 10px;background:var(--card-2);border-radius:10px;color:var(--muted);font-size:13.5px}
.likes .face{width:22px;height:22px;border-radius:6px}
.likes .nm{cursor:copy}
.likes .nm:hover{color:var(--accent);text-decoration:underline;text-underline-offset:3px}
.likes .heart{color:#e25563;font-style:normal;margin-right:2px}
.likes .nm.anon,.likes .face.anon{cursor:default;color:var(--faint)}
.like-toggle{cursor:pointer;user-select:none;display:inline-flex;align-items:center;gap:4px;transition:color .15s}
.like-toggle:hover{color:var(--muted)}
.like-toggle .chev{font-style:normal;font-size:10px;transition:transform .18s ease;transform-origin:center}
.like-toggle[aria-expanded="true"] .chev{transform:rotate(180deg)}
.lk-detail{display:flex;flex-direction:column;gap:8px;margin-top:8px;
  overflow:hidden;max-height:0;opacity:0;
  transition:max-height .32s cubic-bezier(.4,0,.2,1), opacity .26s ease}
/* display:flex 会覆盖 hidden 属性的 UA display:none，必须显式补回（否则默认全展开） */
.lk-detail[hidden]{display:none}
.lk-detail.open{max-height:2000px;opacity:1}
.lk-detail .cmt{animation:cmt-in .28s ease both}
@keyframes cmt-in{from{opacity:0;transform:translateY(-4px)}to{opacity:1;transform:none}}
.cmts{display:flex;flex-direction:column;gap:8px}
.cmt{display:flex;gap:9px;padding:9px 10px;background:var(--card-2);border-radius:10px}
.cmt .face{width:30px;height:30px;border-radius:8px;object-fit:cover;background:var(--card);flex:none}
.cmt .cb{min-width:0;flex:1}
.cmt .cn{font-size:13px;font-weight:600;cursor:copy;width:fit-content}
.cmt .cn:hover{color:var(--accent)}
.cmt .ct{font-size:11.5px;color:var(--faint);margin-left:6px;font-weight:400;font-variant-numeric:tabular-nums}
.cmt .cm{font-size:13.5px;margin-top:2px;overflow-wrap:anywhere;line-height:1.6}
/* 二级回复：左缩进 + 「回复 @X」徽标（@X 用 accent 色强调被回复人） */
.cmt.reply{margin-left:26px;position:relative}
.cmt.reply::before{content:"";position:absolute;left:-16px;top:14px;width:12px;height:1.5px;background:var(--line)}
.cmt .cr{font-size:12px;color:var(--faint);margin-left:6px;font-weight:400}
.cmt .cr i{font-style:normal;color:var(--accent)}

/* 右轨日期导航 */
#rail{position:fixed;top:0;right:var(--scrollbar-w);bottom:0;width:var(--rail-w);z-index:40;user-select:none;-webkit-user-select:none;touch-action:none}
/* rail-track 顶端由 JS 按 header 底部分界动态设置（--rail-top），与吸顶栏下缘齐平 */
#rail-track{position:absolute;top:var(--rail-top, 28px);bottom:28px;right:6px;width:44px;cursor:grab;border-radius:8px}
#rail-track.dragging{cursor:grabbing}
#rail .tick{position:absolute;right:0;pointer-events:none;white-space:nowrap}
#rail .tick.month{width:8px;height:2px;border-radius:1px;background:var(--faint);opacity:.7}
#rail .tick.year{right:12px;font-size:10.5px;font-weight:700;color:var(--faint)}
/* 放大镜：光标附近刻度**上下互相推开** + 微放大，远处按高斯衰减回原位置（不是伸缩宽度）。
   位移吃 transform:translateY；transition 让整组像 jelly 一样回弹。 */
#rail .tick{transition:transform .16s ease, opacity .16s ease;transform-origin:right center;will-change:transform}
#rail-knob{position:absolute;right:2px;width:18px;height:18px;margin-top:-9px;border-radius:50%;background:var(--accent);opacity:.9;pointer-events:none;box-shadow:0 1px 4px var(--scrim)}
#rail-bubble{
  position:fixed;right:calc(var(--rail-w) + var(--scrollbar-w) + 8px);
  /* z 高于吸顶 header(50)：拖到顶部时气泡会滚进 header 底下被裁掉一半 */
  z-index:60;
  padding:4px 10px;border-radius:8px;background:var(--bubble);color:#fff;
  font-size:12.5px;white-space:nowrap;opacity:0;pointer-events:none;transition:opacity .12s ease;
}
#rail-bubble.on{opacity:1}
#to-top{
  position:fixed;right:calc(var(--rail-w) + var(--scrollbar-w) + 10px);bottom:26px;
  width:36px;height:36px;border:1px solid var(--line);border-radius:50%;
  background:var(--card);color:var(--muted);cursor:pointer;font-size:16px;z-index:35;
  box-shadow:var(--shadow);transition:color .15s,border-color .15s;
}
#to-top:hover{color:var(--accent);border-color:var(--accent)}

/* 灯箱 */
#lightbox{position:fixed;inset:0;z-index:100;background:var(--scrim);display:none;place-items:center;cursor:zoom-out;-webkit-backdrop-filter:blur(6px);backdrop-filter:blur(6px)}
#lightbox.on{display:grid}
/* vibe 动效：开=背景淡入 + 图从 0.92 弹到 1（cubic-bezier 弹性）；关=反向 0.18s */
#lightbox{opacity:0;transition:opacity .2s ease}
#lightbox.on{opacity:1}
#lightbox img{max-width:92vw;max-height:92vh;border-radius:10px;box-shadow:0 12px 48px rgba(0,0,0,.5);
  transform:scale(.92);transition:transform .28s cubic-bezier(.34,1.4,.64,1)}
#lightbox.on img{transform:scale(1)}
#lightbox.closing{opacity:0}
#lightbox.closing img{transform:scale(.92)}

/* 相册瀑布流：columns 自适应列数，图按原始比例；点图跳回原帖 */
#wall{max-width:1100px;margin:22px auto 80px;padding:0 16px;columns:4 220px;column-gap:10px}
#wall .wcard{break-inside:avoid;margin-bottom:10px;position:relative;cursor:pointer;
  border-radius:12px;overflow:hidden;background:var(--card);border:1px solid var(--line-soft);
  transition:transform .18s ease, box-shadow .18s ease}
#wall .wcard:hover{transform:translateY(-2px);box-shadow:0 6px 20px color-mix(in srgb,var(--scrim) 60%,transparent)}
#wall .wcard img{width:100%;display:block;min-height:60px;background:var(--card-2)}
#wall .wcard .wm{padding:7px 10px;font-size:12px;color:var(--muted);
  display:flex;justify-content:space-between;gap:8px}
#wall .wcard .wm b{color:var(--faint);font-weight:500;white-space:nowrap}
#empty{display:none;text-align:center;color:var(--faint);padding:80px 20px}
#sentinel{height:2px}
mark{background:color-mix(in srgb,#ffd54a 55%,transparent);color:inherit;border-radius:2px;padding:0 1px}
/* 新渲染块淡入：只有进入视口前的短暂 0.2s，不挡滚动 */
.post,.ym{animation:fade-in .2s ease both}
@keyframes fade-in{from{opacity:0}to{opacity:1}}
@media (prefers-reduced-motion:reduce){
  .post,.ym,.lk-detail .cmt{animation:none}
  #rail .tick,#lightbox,#lightbox img{transition:none}
  *{scroll-behavior:auto !important}
}
/* 窄屏（视口窄于内容栏）：页头收成两行——①头像 + 搜索 + 两个圆按钮 ②分类标签单行横滑。
   昵称让位给下面的 hero（那里有一张 84px 大号昵称，吸顶栏不再重复）；分类横滑靠右缘露出
   半个标签当可滚动的暗示，比折两行省 41px（手机屏很贵）。
   搜索框**沿用桌面端的 300px 封顶**（窄屏不铺满）：跨断点时宽度不跳（641 与 640 都是 300），
   长到 300 就停，剩下的空白由 #grid-mode 的 auto margin 吃掉、把圆按钮顶到右边。
   搜索框与 .srow 都 flex-basis:0——换行判断只看理想尺寸，输入框默认宽（约 194px）会把
   主题按钮顶到第二行（320px 实测）。标签横滑用负边距出血到屏幕边，首尾仍对齐 16px 主栏。 */
@media (max-width:640px){
  .brand{flex-wrap:wrap;row-gap:10px}
  .brand-t{display:none}
  .brand .spring{display:none}
  /* gap:0 + 计数非空才给间距：没搜索时那句「匹配 N 条」是空 span，别让它把搜索框右缘缩进来 */
  .srow{display:flex;order:0;flex:1 1 0;max-width:300px;gap:0;align-items:center;min-width:0}
  #qcount:not(:empty){margin-left:10px}
  .brand #q{flex:1 1 0;min-width:0;max-width:none}
  #grid-mode{margin-left:auto}
  #cats{flex-wrap:nowrap;overflow-x:auto;scrollbar-width:none;margin:0 -16px;padding:0 16px}
  #cats::-webkit-scrollbar{display:none}
  #cats button{flex:none}
}
/* 更窄（<340px）：搜索框至少要有 ~180px 才用得起来，头像让位（hero 里还有一张 84px 的） */
@media (max-width:339px){
  .brand #me-face,.brand .logo{display:none}
}
@media (max-width:560px){
  body{padding-right:var(--scrollbar-w)}
  #rail,#to-top{display:none}
  .post{padding-left:18px}
  .post::before,.ym::before,#tl::before{display:none}
}
</style>
</head>
<body>
<header id="top">
  <div class="brand" id="brand">
    <img id="me-face" src="__AV__" alt="">
    <span class="logo" style="display:none">空</span>
    <span class="brand-t">__NICK__ 的时光轴</span>
    <div class="srow">
      <input id="q" type="search" placeholder="搜索全文…" autocomplete="off">
      <span id="qcount"></span>
    </div>
    <span class="spring"></span>
    <button id="grid-mode" type="button" title="相册模式：浏览全部图片" aria-label="相册模式">
      <i class="g1"></i><i class="g2"></i><i class="g3"></i><i class="g4"></i>
    </button>
    <button id="theme" type="button" title="切换浅色/深色" aria-label="切换主题">🌙</button>
  </div>
  <div class="toolbar">
    <nav id="cats"></nav>
  </div>
</header>
<section id="hero">
  <img class="hero-face" src="__AV__" alt="">
  <h1 class="hero-name">__NICK__</h1>
  <p class="hero-stat" id="hero-stat"></p>
</section>
<main id="tl"></main>
<main id="wall" hidden></main>
<div id="empty">没有符合条件的内容</div>
<div id="sentinel"></div>
<div id="rail" hidden>
  <div id="rail-track"><div id="rail-ticks"></div><div id="rail-knob"></div></div>
</div>
<div id="rail-bubble"></div>
<button id="to-top" type="button" title="回到顶部" hidden>↑</button>
<div id="lightbox"><img alt="预览"></div>
<div id="tip" role="tooltip"></div>

<script id="qzone-data" type="application/json">__DATA__</script>
<script>
"use strict";
var DATA = JSON.parse(document.getElementById("qzone-data").textContent);
var ME = DATA.me, NICK = DATA.nick, MY_AVATAR = DATA.av;
var NAMELESS = "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='48' height='48'%3E%3Crect width='48' height='48' fill='%23dfe3ea'/%3E%3C/svg%3E";
var tabsEl = document.getElementById("cats");
var tl = document.getElementById("tl");
var topEl = document.getElementById("top");
var qEl = document.getElementById("q");
var qcount = document.getElementById("qcount");
var emptyEl = document.getElementById("empty");
var rail = document.getElementById("rail");
var railTrack = document.getElementById("rail-track");
var railTicks = document.getElementById("rail-ticks");
var railKnob = document.getElementById("rail-knob");
var railBubble = document.getElementById("rail-bubble");
var toTop = document.getElementById("to-top");
var lightbox = document.getElementById("lightbox");
var lightImg = lightbox.querySelector("img");

/* ---------- 工具 ---------- */
function esc(s){
  return String(s == null ? "" : s).replace(/[&<>"']/g, function(c){
    return {"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c];
  });
}
function copyText(text){
  return new Promise(function(res){
    if (navigator.clipboard && window.isSecureContext){
      navigator.clipboard.writeText(text).then(function(){res(true);}, function(){res(legacy());});
    } else res(legacy());
    function legacy(){
      var ta = document.createElement("textarea");
      ta.value = text; ta.setAttribute("readonly","");
      ta.style.cssText = "position:fixed;top:-1000px;opacity:0";
      document.body.appendChild(ta); ta.select();
      var ok = false;
      try { ok = document.execCommand("copy"); } catch(e){}
      document.body.removeChild(ta); return ok;
    }
  });
}
/* ---------- 全局 tooltip：QQ 号悬停 + 复制成功提示（content-visibility 裁不掉） ---------- */
var tip = document.getElementById("tip");
var tipTimer = null;
function tipShow(el, text, ok){
  tip.textContent = text;
  tip.classList.toggle("ok", !!ok);
  var r = el.getBoundingClientRect();
  tip.style.left = Math.max(8, r.left) + "px";
  tip.style.top = (r.bottom + 6) + "px";
  tip.classList.add("on");
}
function tipHide(){ tip.classList.remove("on"); }
document.addEventListener("mouseover", function(e){
  var el = e.target && e.target.closest ? e.target.closest("[data-u]") : null;
  if (!el || el.dataset.copied){ return; }
  clearTimeout(tipTimer);
  tipShow(el, "QQ " + el.getAttribute("data-u"));
});
document.addEventListener("mouseout", function(e){
  if (e.target && e.target.closest && e.target.closest("[data-u]")){
    tipTimer = setTimeout(tipHide, 120);
  }
});
function markCopied(el){
  if (el.dataset.copied) return;
  el.dataset.copied = "1";
  tipShow(el, "✓ 已复制", true);
  setTimeout(function(){
    delete el.dataset.copied;
    tipHide();
  }, 1400);
}

/* ---------- 相册模式：瀑布流浏览全部图片，点图回原帖 ---------- */
var gridBtn = document.getElementById("grid-mode");
var wall = document.getElementById("wall");
var wallBuilt = false;
function buildWall(){
  if (wallBuilt) return;
  wallBuilt = true;
  var frag = [];
  DATA.posts.forEach(function(p, idx){
    if (!p.pics) return;
    var m, re = /src="([^"]+)"/g, first = true;
    while ((m = re.exec(p.pics))){
      frag.push('<div class="wcard" data-i="' + idx + '">' +
        '<img src="' + m[1] + '" loading="lazy" decoding="async" alt="">' +
        (first ? '<div class="wm"><span>' + esc(p.a) + '</span><b>' + esc(p.d) + '</b></div>' : '') +
        '</div>');
      first = false;
    }
  });
  wall.innerHTML = frag.join("");
}
function setMode(wallOn){
  gridBtn.classList.toggle("active", wallOn);
  wall.hidden = !wallOn;
  tl.hidden = wallOn;
  emptyEl.style.display = "none";
  rail.hidden = wallOn;
  toTop.hidden = wallOn || window.scrollY < 400;
  if (wallOn){ buildWall(); window.scrollTo(0, 0); }
  else { applyFilter(false); }
}
gridBtn.addEventListener("click", function(){ setMode(!gridBtn.classList.contains("active")); });

/* ---------- 主题：跟随系统 prefers-color-scheme；手动切过的那次起由 localStorage 接管 ---------- */
var themeBtn = document.getElementById("theme");
var manualTheme = null;
try { manualTheme = localStorage.getItem("qzone-theme"); } catch(e){}
function systemTheme(){
  return window.matchMedia && window.matchMedia("(prefers-color-scheme: light)").matches
    ? "light" : "dark";
}
function applyTheme(t){
  document.documentElement.setAttribute("data-theme", t);
  themeBtn.textContent = t === "light" ? "☀️" : "🌙";
}
applyTheme(manualTheme === "light" || manualTheme === "dark" ? manualTheme : systemTheme());
var mq = window.matchMedia ? window.matchMedia("(prefers-color-scheme: light)") : null;
if (mq && mq.addEventListener) mq.addEventListener("change", function(){
  if (manualTheme !== "light" && manualTheme !== "dark") applyTheme(systemTheme());
});
themeBtn.addEventListener("click", function(){
  var next = document.documentElement.getAttribute("data-theme") === "light" ? "dark" : "light";
  manualTheme = next;
  try { localStorage.setItem("qzone-theme", next); } catch(e){}
  applyTheme(next);
});

/* ---------- 分类标签 ---------- */
DATA.tabs.forEach(function(tb){
  var b = document.createElement("button");
  b.type = "button";
  b.dataset.cat = tb.k;
  b.setAttribute("aria-pressed", tb.k === "all" ? "true" : "false");
  b.innerHTML = esc(tb.n) + '<span class="n">' + tb.c + "</span>";
  b.addEventListener("click", function(){ setCategory(tb.k); });
  tabsEl.appendChild(b);
});
var catButtons = [].slice.call(tabsEl.querySelectorAll("button"));
var curCat = "all";
function setCategory(cat){
  curCat = cat;
  catButtons.forEach(function(b){ b.setAttribute("aria-pressed", String(b.dataset.cat === cat)); });
  applyFilter(true);
}

/* ---------- 搜索（180ms 防抖） ---------- */
var searchTimer = null;
qEl.addEventListener("input", function(){
  clearTimeout(searchTimer);
  searchTimer = setTimeout(function(){ applyFilter(false); }, 180);
});

/* ---------- 数据 → HTML（markup 在服务端已过 html.escape，这里只拼结构、esc 纯文本） ---------- */
function highlight(html, needle){
  if (!needle) return html;
  var out = "", i = 0, low = html.toLowerCase(), nl = needle.toLowerCase();
  while (true){
    var j = low.indexOf(nl, i);
    if (j < 0){ out += html.slice(i); break; }
    out += html.slice(i, j) + "<mark>" + html.slice(j, j + needle.length) + "</mark>";
    i = j + needle.length;
  }
  return out;
}
function postHtml(p, idx, needle){
  var mine = p.a === NICK;
  var h = '<article class="post' + (mine ? " me" : "") + '" data-i="' + idx + '">';
  h += '<div class="p-head"><img class="p-face" src="' + esc(p.av || NAMELESS) + '" alt="">';
  h += '<div class="p-who"><div class="p-name' + (mine ? " mine" : "") + '" data-u="' + esc(ME) + '">' + esc(p.a) + '</div>';
  h += '<div class="p-time">' + esc(p.t) + "</div></div></div>";
  h += '<div class="p-msg">' + highlight(p.m, needle) + "</div>";
  h += p.pics || "";
  if (p.lk.length){
    // 默认胶囊横排（扫一眼热度）；点标题展开成竖排卡片，带每个人的点赞时间 + stagger 淡入。
    h += '<div class="box"><div class="box-title like-toggle" role="button" tabindex="0" aria-expanded="false">点赞（' + p.lk.length + '）<i class="chev">▾</i></div>';
    h += '<div class=\"likes\"><i class="heart">❤</i>';
    p.lk.forEach(function(it){
      h += it.h;
      h += '<span class="nm' + (it.anon ? " anon" : "") + '"' + (it.u ? ' data-u="' + esc(it.u) + '"' : "") + ">" + esc(it.n) + "</span>";
    });
    h += '</div><div class="lk-detail" hidden>';
    p.lk.forEach(function(it, i){
      h += '<div class="cmt" style="animation-delay:' + (i * 25) + 'ms">' + it.h;
      h += '<div class="cb"><span class="cn"' + (it.u ? ' data-u="' + esc(it.u) + '"' : "") + ">" + esc(it.n) + "</span>";
      if (it.t) h += '<span class="ct">' + esc(it.t) + "</span>";
      h += "</div></div>";
    });
    h += "</div></div>";
  }
  if (p.tk.length){
    h += '<div class="box"><div class="box-title">评论·回复（' + p.tk.length + "）</div><div class=\\"cmts\\">";
    p.tk.forEach(function(it){
      h += '<div class="cmt' + (it.r ? " reply" : "") + '">' + it.h;
      h += '<div class="cb"><span class="cn"' + (it.u ? ' data-u="' + esc(it.u) + '"' : "") + ">" + esc(it.n) + "</span>";
      if (it.r) h += '<span class="cr">回复 <i>' + esc(it.r) + "</i></span>";
      if (it.t) h += '<span class="ct">' + esc(it.t) + "</span>";
      if (it.m) h += '<div class="cm">' + highlight(it.m, needle) + "</div>";
      h += "</div></div>";
    });
    h += "</div></div>";
  }
  h += "</article>";
  return h;
}

/* ---------- 分块渲染：IntersectionObserver 哨兵，每块 40 帖、每帧最多 3 块 ---------- */
var curNeedle = "", chunks = [], current = 0, rendering = false;
var sentinel = document.getElementById("sentinel");
var CHUNK = 40;
function stripTags(html){
  return html.replace(/<[^>]*>/g, "");
}
function computeChunks(){
  var idxs = [];
  var needle = curNeedle.toLowerCase();
  for (var i = 0; i < DATA.posts.length; i++){
    var p = DATA.posts[i];
    if (curCat !== "all" && p.c !== curCat) continue;
    if (needle){
      var hay = (p.a + " " + stripTags(p.m) + " " + p.t + " " + p.d).toLowerCase();
      var hit = hay.indexOf(needle) >= 0;
      for (var k = 0; k < p.tk.length && !hit; k++) hit = (p.tk[k].n + " " + p.tk[k].m).toLowerCase().indexOf(needle) >= 0;
      for (k = 0; k < p.lk.length && !hit; k++) hit = p.lk[k].n.toLowerCase().indexOf(needle) >= 0;
      if (!hit) continue;
    }
    idxs.push(i);
  }
  chunks = [];
  for (var s = 0; s < idxs.length; s += CHUNK) chunks.push(idxs.slice(s, s + CHUNK));
}
function ymLabel(p){
  return (p.y || "???") + "年" + (p.mo || "??") + "月";
}
function renderChunk(ci){
  var idxs = chunks[ci];
  var html = "";
  var lastYM = ci > 0 ? ymLabel(DATA.posts[chunks[ci - 1][chunks[ci - 1].length - 1]]) : null;
  idxs.forEach(function(pi){
    var p = DATA.posts[pi];
    var lab = ymLabel(p);
    if (lab !== lastYM){ html += '<div class="ym">' + esc(lab) + "</div>"; lastYM = lab; }
    html += postHtml(p, pi, curNeedle);
  });
  return html;
}
function renderMore(){
  if (rendering || current >= chunks.length) return;
  rendering = true;
  var html = "";
  var n = 0;
  while (current < chunks.length && n < 3){
    html += renderChunk(current);
    current++; n++;
  }
  tl.insertAdjacentHTML("beforeend", html);
  rendering = false;
  if (current >= chunks.length) io.unobserve(sentinel);
  rebuildRail();
}
function applyFilter(scrollTop){
  curNeedle = (qEl.value || "").trim();
  tl.innerHTML = "";
  current = 0;
  computeChunks();
  var total = 0;
  chunks.forEach(function(c){ total += c.length; });
  qcount.textContent = curNeedle ? "匹配 " + total + " 条" : "";
  qcount.className = curNeedle ? "on" : "";
  emptyEl.style.display = chunks.length ? "none" : "block";
  if (chunks.length) io.observe(sentinel);
  if (scrollTop) window.scrollTo(0, 0);
  renderMore();
  syncKnob();
}
var io = new IntersectionObserver(function(entries){
  if (entries[0].isIntersecting) renderMore();
}, {rootMargin: "1400px"});

/* 点赞展开/收起（委托在 document，和复制一样走 closest） */
document.addEventListener("click", function(e){
  var t = e.target && e.target.closest ? e.target.closest(".like-toggle") : null;
  if (!t) return;
  var open = t.getAttribute("aria-expanded") === "true";
  t.setAttribute("aria-expanded", String(!open));
  var box = t.parentElement.querySelector(".lk-detail");
  if (!box) return;
  if (open){
    // 收起：先撤 .open 让 max-height/opacity 过渡回去，动画完再 hidden
    box.classList.remove("open");
    box.style.maxHeight = box.scrollHeight + "px";   // 从当前高度收，不跳变
    requestAnimationFrame(function(){
      box.style.maxHeight = "";
      box._hideTimer = setTimeout(function(){ box.hidden = true; }, 320);
    });
  } else {
    clearTimeout(box._hideTimer);
    box.hidden = false;
    box.style.maxHeight = "0px";
    requestAnimationFrame(function(){
      box.classList.add("open");
      box.style.maxHeight = "";
    });
  }
});
/* 键盘 Enter/Space 也切，和滚屏键不冲突 */
document.addEventListener("keydown", function(e){
  if (e.key !== "Enter" && e.key !== " ") return;
  var t = e.target.closest && e.target.closest(".like-toggle");
  if (!t) return;
  e.preventDefault();
  t.click();
});

wall.addEventListener("click", function(e){
  var card = e.target && e.target.closest ? e.target.closest(".wcard") : null;
  if (!card) return;
  var idx = +card.dataset.i;
  setMode(false);
  // 目标帖可能还没渲染进 DOM（时间线分块、只出前几块）：先把目标所在块之前的块全渲染完。
  function chunkOf(i){
    for (var c = 0; c < chunks.length; c++) if (chunks[c].indexOf(i) >= 0) return c;
    return -1;
  }
  var ci = chunkOf(idx);
  if (ci < 0){
    // 目标被当前搜索/分类过滤掉了：清掉过滤重来（从相册点图就是要看原帖，别让旧过滤挡路）
    qEl.value = ""; curCat = "all";
    catButtons.forEach(function(b){ b.setAttribute("aria-pressed", String(b.dataset.cat === "all")); });
    applyFilter(false);
    ci = chunkOf(idx);
    if (ci < 0) return;
  }
  while (current <= ci) renderMore();   // 同步拉满到目标块
  // 双 rAF：第一帧让浏览器完成新块布局，第二帧再量位置——单 rAF 量到的是
  // content-visibility 估算高度，图一加载上方内容撑高，目标帖就被推到"下一屏"去了。
  requestAnimationFrame(function(){
    requestAnimationFrame(function(){
      var target = tl.querySelector('.post[data-i="' + idx + '"]');
      if (!target) return;
      var top = target.getBoundingClientRect().top + window.scrollY - topEl.offsetHeight - 8;
      window.scrollTo({top: top, behavior: "auto"});
      // 点的是该帖第几张就开哪张：按 wall 卡的 src 在帖内配对，配不上退回第一张
      var wsrc = card.querySelector("img").getAttribute("src");
      var img = null, nodes = target.querySelectorAll(".imgs img");
      for (var i = 0; i < nodes.length; i++){
        if (nodes[i].getAttribute("src") === wsrc){ img = nodes[i]; break; }
      }
      if (!img && nodes.length) img = nodes[0];
      // 灯箱等滚动落位后再开（不然弹窗盖住滚动过程，落点反而看不清）
      setTimeout(function(){
        if (img && img.dataset.full) openLB(img.dataset.full);
      }, 120);
    });
  });
});

/* ---------- 复制 QQ：事件委托（.p-name / .msg-name / .nm / .cn / 头像都挂 data-u） ---------- */
document.addEventListener("click", function(e){
  var t = e.target;
  if (t.closest && t.closest("#lightbox")){ closeLB(); return; }
  if (t.tagName === "IMG" && t.dataset && t.dataset.full){ openLB(t.dataset.full); return; }
  var el = t.closest ? t.closest("[data-u]") : null;
  if (!el) return;
  var u = el.getAttribute("data-u");
  if (!u) return;
  copyText(u).then(function(ok){ if (ok) markCopied(el); });
});
document.addEventListener("keydown", function(e){
  if (e.key === "Escape" && lightbox.classList.contains("on")) closeLB();
});
function openLB(src){
  clearTimeout(lightbox._closeTimer);
  lightbox.classList.remove("closing");
  lightImg.src = src;
  lightbox.classList.add("on");
}
function closeLB(){
  if (!lightbox.classList.contains("on")) return;
  lightbox.classList.add("closing");
  lightbox._closeTimer = setTimeout(function(){
    lightbox.classList.remove("on", "closing");
    lightImg.removeAttribute("src");
  }, 180);
}

/* ---------- 右轨日期导航：刻度按可见帖子的序号排布（与空间手感的拖动条一致） ---------- */
/* 顶端与吸顶 header 的下缘对齐：--rail-top 每次布局变化时刷新 */
function syncRailTop(){
  document.documentElement.style.setProperty("--rail-top", topEl.offsetHeight + "px");
}
window.addEventListener("resize", syncRailTop);
/* 滚动条真实占位：CSS 里 --scrollbar-w 只能拍一个 15px（max(0px,15px)），而叠加式滚动条
   （macOS 默认 / VS Code 内置浏览器）实际占 0px——窄屏会白留 15px，左右边距不对称。
   按实测值改写，body 右边距、右轨、气泡、回到顶部一起对齐。 */
function syncScrollbarW(){
  document.documentElement.style.setProperty(
    "--scrollbar-w", Math.max(0, window.innerWidth - document.documentElement.clientWidth) + "px");
}
window.addEventListener("resize", syncScrollbarW);
function visibleIdxs(){
  var out = [];
  for (var c = 0; c < current; c++){
    var ch = chunks[c];
    for (var i = 0; i < ch.length; i++) out.push(ch[i]);
  }
  return out;
}
function rebuildRail(){
  railTicks.textContent = "";
  var idxs = visibleIdxs();
  rail.hidden = idxs.length === 0;
  toTop.hidden = window.scrollY < 400;
  var lastYM = null, seenY = {};
  idxs.forEach(function(pi, i){
    var p = DATA.posts[pi];
    var lab = ymLabel(p);
    if (lab === lastYM) return;
    lastYM = lab;
    var tick = document.createElement("div");
    tick.style.top = (i / idxs.length * 100) + "%";
    if (seenY[p.y]) tick.className = "tick month";
    else { seenY[p.y] = true; tick.className = "tick year"; tick.textContent = p.y; tick.dataset.yr = p.y; }
    railTicks.appendChild(tick);
  });
  // 3.1: 密集年（如 2024/2025/2026 连排）年号叠罗汉：**最新的 5 个**保留年号文字
  // （用户从顶往下翻，先看到的是最近的时间），更老的退化为窄线；
  // hover 放大镜（magnify）在指针附近时会把窄线恢复成年号。
  var years = [].slice.call(railTicks.querySelectorAll(".tick.year"));
  var SHOW = 5;
  years.forEach(function(t){ t.dataset.fold = ""; });   // 先全标记为「可折叠」
  if (years.length > SHOW){
    // years[0] 最老、years[len-1] 最新；保留末尾 5 个（最新）
    years.slice(0, years.length - SHOW).forEach(function(t){
      t.className = "tick month";
      t.textContent = "";
      t.dataset.fold = t.dataset.yr || "";   // 折叠时记住自己的年号，hover 恢复
    });
  } else {
    years.forEach(function(t){ delete t.dataset.fold; });
  }
  syncKnob();
}
function indexFromClientY(clientY){
  var idxs = visibleIdxs();
  if (!idxs.length) return 0;
  var box = railTrack.getBoundingClientRect();
  var ratio = Math.max(0, Math.min(1, (clientY - box.top) / box.height));
  return Math.round(ratio * (idxs.length - 1));
}
function scrollToIndex(index, behavior){
  var idxs = visibleIdxs();
  if (!idxs.length) return;
  var target = tl.querySelector('.post[data-i="' + idxs[Math.min(index, idxs.length - 1)] + '"]');
  if (!target) return;
  var top = target.getBoundingClientRect().top + window.scrollY - topEl.offsetHeight - 8;
  window.scrollTo({top: top, behavior: behavior || "auto"});
}
/* 圆点跟随滚动：按首帖顶部位移 / 平均块高估算序号（分块渲染下不能二分查不存在的节点） */
function syncKnob(){
  var idxs = visibleIdxs();
  if (!idxs.length) return;
  var nodes = tl.querySelectorAll(".post");
  if (!nodes.length) return;
  var line = topEl.offsetHeight + 1;
  var firstTop = nodes[0].getBoundingClientRect().top;
  var est = Math.floor((line - firstTop) / 300);
  est = Math.max(0, Math.min(idxs.length - 1, est));
  railKnob.style.top = ((est + 1) / idxs.length * 100) + "%";
  toTop.hidden = window.scrollY < 400;
}
/* 放大镜（dock 纵向散射）：光标附近的刻度上下互相推开 + 微放大，远处按高斯衰减回原位。
   位移吃 transform:translateY，transition 让整组像 jelly 一样回弹；不是伸缩宽度。 */
var MAG_RADIUS = 80, MAG_PUSH = 16, MAG_SCALE = 1.5;
function magnify(clientY){
  var trackTop = railTrack.getBoundingClientRect().top;
  var center = clientY - trackTop;
  var ticks = [].slice.call(railTicks.querySelectorAll(".tick"));
  var n = ticks.length;
  if (!n) return;
  var ys = ticks.map(function(t){
    // offsetTop 相对 offsetParent；rail-track 是 position:absolute 所以就是它。
    // 比 getBoundingClientRect 便宜（不强制整页 layout），mousemove 高频下更稳。
    return t.offsetTop + t.offsetHeight / 2;
  });
  var gauss = ys.map(function(y){
    var d = y - center;
    return Math.exp(-(d * d) / (2 * (MAG_RADIUS / 2) * (MAG_RADIUS / 2)));
  });
  ticks.forEach(function(t, j){
    var offset = 0;
    for (var i = 0; i < n; i++){
      if (i === j) continue;
      if ((ys[i] < center) === (ys[j] < center))
        offset += (ys[j] < center ? -1 : 1) * MAG_PUSH * gauss[i];
    }
    var s = 1 + (MAG_SCALE - 1) * gauss[j];
    t.style.transform = "translateY(" + offset.toFixed(1) + "px) scale(" + s.toFixed(3) + ")";
    t.style.opacity = (0.68 + 0.32 * gauss[j]).toFixed(2);
    // 折叠的年号 tick：靠近光标时恢复文字，远了再折回去
    if (t.dataset.fold){
      if (gauss[j] > 0.35){ t.className = "tick year"; t.textContent = t.dataset.fold; }
      else if (gauss[j] < 0.1){ t.className = "tick month"; t.textContent = ""; }
    }
  });
}
function unmagnify(){
  [].slice.call(railTicks.querySelectorAll(".tick")).forEach(function(t){
    t.style.transform = ""; t.style.opacity = "";
  });
}

var scrubbing = false;
function scrubTo(clientY){
  var idxs = visibleIdxs();
  if (!idxs.length) return;
  var index = indexFromClientY(clientY);
  scrollToIndex(index);
  railKnob.style.top = ((index + 1) / idxs.length * 100) + "%";
  var box = railTrack.getBoundingClientRect();
  railBubble.style.top = (box.top + (index / idxs.length) * box.height - 14) + "px";
  railBubble.textContent = DATA.posts[idxs[index]].d || "";
  railBubble.classList.add("on");
}
railTrack.addEventListener("pointerdown", function(e){
  scrubbing = true;
  railTrack.classList.add("dragging");
  if (railTrack.setPointerCapture) railTrack.setPointerCapture(e.pointerId);
  scrubTo(e.clientY);
  e.preventDefault();
});
railTrack.addEventListener("pointermove", function(e){
  magnify(e.clientY);
  if (scrubbing) scrubTo(e.clientY);
});
rail.addEventListener("mousemove", function(e){ if (!scrubbing) magnify(e.clientY); });
rail.addEventListener("mouseleave", function(){ unmagnify(); });
["pointerup", "pointercancel"].forEach(function(name){
  railTrack.addEventListener(name, function(){
    scrubbing = false;
    railTrack.classList.remove("dragging");
    railBubble.classList.remove("on");
  });
});
toTop.addEventListener("click", function(){ window.scrollTo({top: 0, behavior: "smooth"}); });

var scrollQueued = false;
window.addEventListener("scroll", function(){
  if (scrollQueued) return;
  scrollQueued = true;
  requestAnimationFrame(function(){
    scrollQueued = false;
    if (!scrubbing) syncKnob();
  });
}, {passive: true});
window.addEventListener("resize", function(){ if (!scrubbing) syncKnob(); });

/* 本人头像本地不存在则退回占位（离线导出没跑 --with-pics 时是灰块，不裂图） */
(function(){
  var probe = new Image();
  probe.addEventListener("error", function(){ MY_AVATAR = NAMELESS; });
  probe.src = MY_AVATAR;
})();

/* 本人头像：本地没有（没跑 --with-pics）就退回「空」字标 */
(function(){
  var face = document.getElementById("me-face");
  if (!face) return;
  face.addEventListener("error", function(){
    face.style.display = "none";
    var logo = face.nextElementSibling;
    if (logo) logo.style.display = "grid";
  });
  face.src = MY_AVATAR || NAMELESS;
})();

/* 首屏统计：帖子数 + 年份跨度 + 互动总数（tabular-nums 对齐数字） */
(function(){
  var el = document.getElementById("hero-stat");
  if (!el) return;
  var years = [], likes = 0, talks = 0;
  DATA.posts.forEach(function(p){
    if (p.y) years.push(+p.y);
    likes += p.lk.length; talks += p.tk.length;
  });
  if (!years.length){ el.style.display = "none"; return; }
  var y0 = Math.min.apply(null, years), y1 = Math.max.apply(null, years);
  var span = y0 === y1 ? y0 + " 年" : (y1 - y0 + 1) + " 年 · " + y0 + "–" + y1;
  el.innerHTML = "<b>" + DATA.posts.length + "</b> 条动态 · " + span +
    " · <b>" + likes + "</b> 次赞 · <b>" + talks + "</b> 条评论";
})();

/* 首屏 */
syncRailTop();
syncScrollbarW();
applyFilter(false);
</script>
</body>
</html>
"""
