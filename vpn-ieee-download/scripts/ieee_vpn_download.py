# -*- coding: utf-8 -*-
"""
IEEE Xplore VPN 批量论文下载脚本
通过 Chrome CDP 连接已打开的浏览器（走 VPN/机构代理），
在浏览器页面内使用 fetch 获取 PDF（解决代理穿透问题）

原理：
  - Playwright 的 page.context.request.get() 不走浏览器代理
  - 浏览器内的 fetch() 走浏览器代理 → 通过 page.evaluate 执行 fetch 获取 PDF 的 base64
  - 在 Python 端解码后保存为 .pdf 文件

作者: Claude Code
"""
import io, sys, base64, os, re, time, json, urllib.parse

# 解决 Windows 终端 UTF-8 输出问题
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

from playwright.sync_api import sync_playwright


# ============================================================
# 配置默认参数（可通过命令行参数覆盖）
# ============================================================
DEFAULT_QUERY = "(refined petroleum OR product oil OR refined oil) AND (scheduling OR distribution OR dispatch) AND optimization"
DEFAULT_START_YEAR = 2020
DEFAULT_END_YEAR = 2026
DEFAULT_SORT = "citations"  # citations | date | relevance
DEFAULT_COUNT = 10
DEFAULT_OUTPUT_DIR = "./IEEE_Results"


# ============================================================
# 核心函数
# ============================================================

def parse_args():
    """
    解析命令行参数，格式: python script.py "关键词" 2020 2026 citations 10 "./output"

    返回 dict: {query, start_year, end_year, sort, count, output_dir, chrome_port}
    """
    args = sys.argv[1:]
    params = {
        "query": DEFAULT_QUERY,
        "start_year": DEFAULT_START_YEAR,
        "end_year": DEFAULT_END_YEAR,
        "sort": DEFAULT_SORT,
        "count": DEFAULT_COUNT,
        "output_dir": DEFAULT_OUTPUT_DIR,
        "chrome_port": 9222,
    }

    if not args:
        return params

    # 尝试解析管道格式: keyword | start end | sort | count | output_dir
    full_text = " ".join(args)
    if "|" in full_text:
        parts = [p.strip() for p in full_text.split("|")]
        if parts[0]:
            params["query"] = parts[0]
        if len(parts) >= 2 and parts[1]:
            yrs = parts[1].split()
            if len(yrs) >= 1 and yrs[0].isdigit():
                params["start_year"] = int(yrs[0])
            if len(yrs) >= 2 and yrs[1].isdigit():
                params["end_year"] = int(yrs[1])
        if len(parts) >= 3 and parts[2]:
            params["sort"] = parts[2]
        if len(parts) >= 4 and parts[3].isdigit():
            params["count"] = int(parts[3])
        if len(parts) >= 5 and parts[4]:
            params["output_dir"] = parts[4]
    else:
        # 空格分隔: keyword start_year end_year sort count output_dir
        pos = 0
        if args[pos] and not args[pos].isdigit():
            params["query"] = args[pos]
            pos += 1
        if pos < len(args) and args[pos].isdigit():
            params["start_year"] = int(args[pos])
            pos += 1
        if pos < len(args) and args[pos].isdigit():
            params["end_year"] = int(args[pos])
            pos += 1
        if pos < len(args):
            params["sort"] = args[pos]
            pos += 1
        if pos < len(args) and args[pos].isdigit():
            params["count"] = int(args[pos])
            pos += 1
        if pos < len(args):
            params["output_dir"] = args[pos]

    return params


def connect_chrome(port=9222):
    """通过 CDP 连接到已打开的 Chrome 浏览器"""
    p = sync_playwright().start()
    browser = p.chromium.connect_over_cdp(f"http://localhost:{port}")
    ctx = browser.contexts[0]
    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    # 关闭其他标签页避免混乱
    for pg in ctx.pages[1:]:
        pg.close()
    return p, browser, page


def search_ieee(page, query, start_year, end_year, sort, count):
    """
    搜索 IEEE Xplore 并返回论文列表。

    返回 list[dict]: {title, link, year}
    """
    # 构建搜索 URL
    search_url = (
        "https://ieeexplore.ieee.org/search/searchresult.jsp"
        f"?queryText={urllib.parse.quote(query)}"
        "&highlight=true&returnFacets=ALL&returnType=SEARCH"
        "&matchPubs=true"
        f"&ranges={start_year}_{end_year}_PYear"
        f"&sortType={sort}"
    )

    print(f"  搜索 URL: {search_url}")
    page.goto(search_url, wait_until="networkidle", timeout=60000)
    time.sleep(5)

    # 提取论文列表
    papers = page.evaluate("""
        () => {
            const papers = [];
            const seen = new Set();
            document.querySelectorAll('a[href*="/document/"]').forEach(a => {
                const idMatch = a.href.match(/document\\/(\\d+)/);
                if (!idMatch || seen.has(idMatch[1])) return;
                seen.add(idMatch[1]);
                const heading = a.closest('h2, h3, h4, .title, .result-item-title');
                const title = heading ? heading.textContent.trim() : a.textContent.trim();
                const parentText = (a.closest('li, div, article, section') || a.parentElement)?.textContent || '';
                const yearMatch = parentText.match(/\\b(20[12]\\d)\\b/);
                papers.push({
                    title: title.replace(/\\s+/g, ' ').trim(),
                    link: a.href,
                    year: yearMatch ? yearMatch[1] : ''
                });
            });
            return papers;
        }
    """)

    # 过滤年份
    filtered = [
        p for p in papers
        if p.get('year', '').isdigit() and start_year <= int(p['year']) <= end_year
    ]
    if len(filtered) >= 3:
        papers = filtered

    return papers[:count]


def fetch_pdf_via_browser(page, pdf_url):
    """
    核心方法：通过浏览器内 fetch 获取 PDF（走浏览器代理/VPN）

    返回 bytes 或 None
    """
    # 使用浏览器内的 fetch API（自动携带浏览器代理设置和 Cookie）
    b64_data = page.evaluate(f"""async () => {{
        try {{
            const resp = await fetch('{pdf_url}', {{credentials: 'include'}});
            const blob = await resp.blob();

            // 检查响应大小
            if (blob.size < 1000) {{
                return 'TOO_SMALL:' + blob.size;
            }}

            // 检查 Content-Type 或内容是否为 PDF
            if (blob.type && !blob.type.includes('pdf') && !blob.type.includes('octet')) {{
                // 可能是 HTML（登录页等），尝试用 text 检查
                if (blob.size < 100000) {{
                    const text = await blob.text();
                    if (text.includes('access denied') || text.includes('sign in')) {{
                        return 'AUTH_REQUIRED';
                    }}
                }}
            }}

            // 将 blob 转为 base64 DataURL
            return await new Promise((resolve, reject) => {{
                const reader = new FileReader();
                reader.onload = () => resolve(reader.result);
                reader.onerror = () => reject('FileReader error');
                reader.readAsDataURL(blob);
            }});
        }} catch(e) {{
            return 'FETCH_ERROR:' + e.message;
        }}
    }}""")

    if b64_data and b64_data.startswith('data:'):
        _, encoded = b64_data.split(',', 1)
        pdf_bytes = base64.b64decode(encoded)
        if b"%PDF" in pdf_bytes[:500] or len(pdf_bytes) > 50000:
            return pdf_bytes

    return None


def try_download_paper(page, doc_id, title, output_dir, idx):
    """
    尝试多种方式下载单篇论文

    返回 True/False
    """
    safe_title = re.sub(r'[<>:"/\\|?*]', "", title)[:80].strip() or f"paper_{idx}"
    print(f"\n  [{idx}] {safe_title[:55]}...")

    link = f"https://ieeexplore.ieee.org/document/{doc_id}"

    # 打开论文详情页（走 VPN）
    try:
        page.goto(link, wait_until="networkidle", timeout=30000)
        time.sleep(3)
    except Exception as e:
        print(f"      页面加载失败: {str(e)[:60]}")
        return False

    # 检查访问权限
    page_text = page.evaluate("document.body?.innerText?.toLowerCase() || ''")
    if "access denied" in page_text or ("your institution" not in page_text and "sign in" in page_text and "access" in page_text):
        print(f"      [需要机构授权] 请在浏览器中通过 VPN 或机构登录后重试")
        return False

    # --- 方法 1: 查找嵌入 PDF URL（iframe/embed/object）---
    embed_url = page.evaluate("""() => {
        const e = document.querySelector('embed[type="application/pdf"]');
        if (e && e.src) return e.src;
        const i = document.querySelector('iframe[src*="ielx"], iframe[src*=".pdf"]');
        if (i && i.src) return i.src;
        const o = document.querySelector('object[type="application/pdf"]');
        if (o && o.data) return o.data;
        return '';
    }""")

    if embed_url:
        pdf_url = embed_url if embed_url.startswith('http') else f"https://ieeexplore.ieee.org{embed_url}"
        print(f"      找到嵌入 PDF: {pdf_url[:70]}...")
        pdf_data = fetch_pdf_via_browser(page, pdf_url)
        if pdf_data:
            filepath = os.path.join(output_dir, f"{idx:02d}_{safe_title}.pdf")
            with open(filepath, "wb") as f:
                f.write(pdf_data)
            print(f"      ✅ 下载成功 ({len(pdf_data)//1024} KB, 嵌入PDF方式)")
            return True
        print(f"      fetch 嵌入 PDF 失败")

    # --- 方法 2: Stamp URL（IEEE 标准 PDF 服务端点）---
    stamp_url = f"https://ieeexplore.ieee.org/stamp/stamp.jsp?tp=&arnumber={doc_id}"
    pdf_data = fetch_pdf_via_browser(page, stamp_url)
    if pdf_data:
        filepath = os.path.join(output_dir, f"{idx:02d}_{safe_title}.pdf")
        with open(filepath, "wb") as f:
            f.write(pdf_data)
        print(f"      ✅ 下载成功 ({len(pdf_data)//1024} KB, stamp方式)")
        return True

    # --- 方法 3: 找 PDF 按钮并获取 onclick 中的真实 URL ---
    onclick_url = page.evaluate("""() => {
        const all = document.querySelectorAll('a, button');
        for (const el of all) {
            const t = (el.textContent || '').trim().toLowerCase();
            if (t === 'pdf') {
                const oc = el.getAttribute('onclick') || el.parentElement?.getAttribute('onclick') || '';
                const m = oc.match(/['"](https?:[^'"]+)['"]/);
                if (m) return m[1];
            }
        }
        return '';
    }""")
    if onclick_url:
        pdf_data = fetch_pdf_via_browser(page, onclick_url)
        if pdf_data:
            filepath = os.path.join(output_dir, f"{idx:02d}_{safe_title}.pdf")
            with open(filepath, "wb") as f:
                f.write(pdf_data)
            print(f"      ✅ 下载成功 ({len(pdf_data)//1024} KB, onclick方式)")
            return True

    print(f"      ❌ 无法获取 PDF（该论文可能未提供全文）")
    return False


def main():
    # 解析参数
    params = parse_args()
    output_dir = os.path.abspath(params["output_dir"])
    os.makedirs(output_dir, exist_ok=True)

    print("=" * 60)
    print("  IEEE Xplore VPN 批量论文下载工具")
    print("=" * 60)
    print(f"  关键词: {params['query']}")
    print(f"  年份:   {params['start_year']}-{params['end_year']}")
    print(f"  排序:   {params['sort']}")
    print(f"  数量:   {params['count']} 篇")
    print(f"  保存:   {output_dir}")
    print("=" * 60)

    # 连接 Chrome
    print(f"\n[1/4] 连接 Chrome (端口 {params['chrome_port']})...")
    try:
        p, browser, page = connect_chrome(params["chrome_port"])
    except Exception as e:
        print(f"  ❌ 连接失败: {e}")
        print(f"\n  请确保 Chrome 以调试模式启动：")
        print(f'  start chrome --remote-debugging-port={params["chrome_port"]}')
        print(f"  或关闭所有 Chrome 后运行：")
        print(f'  start chrome --remote-debugging-port={params["chrome_port"]} --user-data-dir="./chrome-profile"')
        return
    print(f"  ✅ 已连接")

    try:
        # 搜索
        print(f"\n[2/4] 搜索 IEEE Xplore...")
        print(f"  查询: {params['query']}")
        papers = search_ieee(
            page, params["query"],
            params["start_year"], params["end_year"],
            params["sort"], params["count"]
        )
        print(f"\n  找到 {len(papers)} 篇论文:")
        for i, p in enumerate(papers):
            print(f"    {i+1:2d}. [{p.get('year','??')}] {p['title'][:65]}")

        if not papers:
            print("\n  ❌ 未找到匹配论文，请尝试其他关键词")
            return

        # 保存论文列表
        list_path = os.path.join(output_dir, "papers_list.json")
        with open(list_path, "w", encoding="utf-8") as f:
            json.dump(papers, f, ensure_ascii=False, indent=2)
        print(f"  📋 论文列表已保存: {list_path}")

        # 下载
        print(f"\n[3/4] 下载 PDF..."
              f"\n      提示: 请确保浏览器已通过 VPN 登录 IEEE，否则下载可能失败\n")

        # 检查已下载的文件，避免重复
        existing_titles = set()
        for fname in os.listdir(output_dir):
            if fname.endswith(".pdf"):
                existing_titles.add(fname[3:].replace(".pdf", "").strip()[:25])

        success = 0
        for idx, paper in enumerate(papers, 1):
            doc_id = re.search(r"/document/(\d+)", paper["link"])
            doc_id = doc_id.group(1) if doc_id else None
            if not doc_id:
                print(f"\n  [{idx}] ⏭️ 无文档 ID，跳过")
                continue

            title = paper.get("title", "")
            safe_title = re.sub(r'[<>:"/\\|?*]', "", title)[:25].strip()

            # 跳过已下载
            skip = False
            for et in existing_titles:
                if safe_title[:20] in et or et[:20] in safe_title:
                    print(f"\n  [{idx}] ⏭️ 已下载，跳过: {title[:40]}...")
                    success += 1
                    skip = True
                    break
            if skip:
                continue

            if try_download_paper(page, doc_id, title, output_dir, idx):
                success += 1

            # 下载间隔
            time.sleep(2)

        # 完成
        print(f"\n[4/4] 完成！")
        print(f"\n{'=' * 60}")
        total = len([f for f in os.listdir(output_dir) if f.endswith('.pdf')])
        print(f"  ✅ 本次下载: {success} 篇 | 目录总计: {total} 篇 PDF")
        print(f"  📁 保存路径: {output_dir}")
        print(f"  📋 论文列表: {list_path}")
        print(f"{'=' * 60}")

    finally:
        browser.close()
        p.stop()


if __name__ == "__main__":
    main()
