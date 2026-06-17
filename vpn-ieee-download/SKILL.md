---
name: vpn-ieee-download
description: 通过学校VPN/机构代理访问IEEE Xplore，批量搜索并下载论文PDF。支持任意需要代理认证的学术数据库访问场景。
argument-hint: "[keyword] | [startYear endYear] | [sortBy] | [count] | [outputDir]"
---

# VPN-IEEE-Download: IEEE Xplore 论文批量下载

> **通过学校 VPN 或机构代理访问 IEEE Xplore，自动批量下载论文 PDF**

## 核心流程

```
① 启动Chrome(调试模式) → ② 打开学校VPN(您手动登录) → ③ 进入IEEE(通过VPN)
    → ④ 自动搜索论文 → ⑤ 自动下载前N篇PDF
```

## 解决的问题

| 问题 | 说明 |
|------|------|
| **VPN 代理穿透** | 学校 VPN 通常限定浏览器内的流量才能走代理。`page.context.request.get()` 不走浏览器代理，而 `page.evaluate("fetch()")` 在浏览器内执行，走 VPN |
| **机构认证** | 通过 VPN 进入 IEEE 后自动获得机构访问权限，无需额外登录 IEEE |
| **反爬规避** | 操作在真实浏览器中进行，模拟正常用户行为 |

## 前置条件

1. **Chrome 以调试模式启动**：
   ```bash
   start chrome --remote-debugging-port=9222
   # 或用指定用户目录（推荐，避免与日常浏览冲突）：
   start chrome --remote-debugging-port=9222 --user-data-dir="D:/chrome-profile"
   ```

2. **Python 3.8+** 依赖：
   ```bash
   pip install playwright
   ```

3. **学校 VPN 账号**（或其他 IEEE 机构访问方式）

## 参数说明

两种传参方式：

### 方式一：管道格式（推荐，支持中文关键词）
```
关键词 | 起始年 结束年 | 排序方式 | 下载数量 | 输出路径
```

### 方式二：空格分隔
```
keyword startYear endYear sort count outputDir
```

### 参数列表

| 参数 | 说明 | 默认 |
|------|------|------|
| 关键词 | 检索词（支持 IEEE 高级搜索语法 AND/OR/NOT） | `refined petroleum ... scheduling optimization` |
| 起始年 结束年 | 年份范围 | `2020 2026` |
| 排序 | `citations`(被引) / `date`(日期) / `relevance`(相关度) | `citations` |
| 数量 | 下载前 N 篇 | `10` |
| 输出路径 | PDF 保存目录 | `./IEEE_Results` |

## 使用示例

```bash
# 最小化使用（用默认参数）
python scripts/ieee_vpn_download.py

# 自定义关键词（管道格式，中文友好）
python scripts/ieee_vpn_download.py "成品油调度优化 | 2020 2026 | citations | 10 | ./my_papers"

# 自定义关键词和年份
python scripts/ieee_vpn_download.py "reinforcement learning" 2020 2026 citations 15 ./rl_papers

# 完整参数
python scripts/ieee_vpn_download.py "refined petroleum scheduling" 2021 2025 date 20 D:/papers
```

## 详细操作步骤

### Step 1: 启动 Chrome 调试模式

```bash
start chrome --remote-debugging-port=9222 --user-data-dir="D:/chrome-ieee-profile"
```
> 首次使用需要创建一个专用 Chrome 用户目录，这样书签、密码等与日常浏览隔离。

### Step 2: 登录学校 VPN

脚本会自动打开 VPN 页面，**您需要在 Chrome 中手动输入账号密码完成登录**。

### Step 3: 通过 VPN 进入 IEEE

在 VPN 门户页面找到 IEEE Xplore 链接并点击，确保浏览器当前页面在 `ieeexplore.ieee.org` 域名下。

### Step 4: 运行脚本

```bash
cd 项目目录
python .claude/skills/vpn-ieee-download/scripts/ieee_vpn_download.py "成品油调度优化 | 2020 2026 | citations | 5 | ./papers"
```

脚本会自动：
1. 接管当前 Chrome 标签页
2. 搜索 IEEE Xplore
3. 在浏览器内通过 `fetch()` 下载 PDF（走 VPN 代理）

## 技术原理

### 为什么不能用普通 HTTP 请求？

```
你的代码 → requests.get() → 直连IEEE → ❌ 被墙 / 无机构权限
你的代码 → ctx.request.get() → Playwright CDP → ❌ 不走VPN代理
浏览器内 page.evaluate("fetch()") → 走VPN代理 → ✅ 成功下载
```

### 下载流程图

```
Python脚本                    Chrome浏览器                    IEEE服务器
   │                            │                             │
   │── page.goto(论文详情) ────→│── VPN代理(NAT) ────────────→│
   │                            │←── 返回HTML ────────────────│
   │                            │                             │
   │── evaluate("fetch(stamp)")→│── VPN代理(NAT) ────────────→│
   │                            │←── PDF二进制的base64 ───────│
   │←── 解码base64保存PDF ──────│                             │
```

关键代码：
```python
# 在浏览器内执行 fetch（走浏览器代理/VPN）
b64_data = page.evaluate("""
    async () => {
        const resp = await fetch(pdf_url, {credentials: 'include'});
        const blob = await resp.blob();
        return await new Promise(resolve => {
            const reader = new FileReader();
            reader.onload = () => resolve(reader.result);
            reader.readAsDataURL(blob);
        });
    }
""")

# 解码 base64 保存为 PDF
_, encoded = b64_data.split(',', 1)
pdf_bytes = base64.b64decode(encoded)
with open("paper.pdf", "wb") as f:
    f.write(pdf_bytes)
```

## 输出文件

| 文件 | 说明 |
|------|------|
| `01_论文标题.pdf` | 带序号的 PDF 文件 |
| `papers_list.json` | 论文元数据（标题、链接、年份） |

## 已知限制

| 限制 | 说明 |
|------|------|
| **需要 Chrome 调试模式** | `--remote-debugging-port=9222` 启动 |
| **需要手动登录 VPN** | 无法自动填写密码 |
| **IEEE 权限** | 部分论文即使通过 VPN 也可能无全文权限（仅有摘要） |
| **不支持 IEEE 普通凭据登录** | 只支持通过 VPN/机构代理访问 |
| **Windows 编码** | 需设置 `PYTHONIOENCODING=utf-8`（脚本已内置处理） |

## 原理验证

下载成功时你会在控制台看到：
```
[1] Two-Stage Stochastic Programming for the Refined Oil...
    找到嵌入 PDF: https://ieeexplore.ieee.org/ielx7/.../09125869.pdf...
    ✅ 下载成功 (5623 KB, 嵌入PDF方式)
```

下载失败的可能原因：
```
❌ 无法获取 PDF（该论文可能未提供全文）
    → 该论文在 IEEE 上仅有摘要，无 PDF 全文

[需要机构授权] 请在浏览器中通过 VPN 或机构登录后重试
    → 当前 VPN 会话过期，需重新登录
```

## 文件结构

```
.claude/skills/vpn-ieee-download/
├── SKILL.md                    # 本文档
└── scripts/
    └── ieee_vpn_download.py   # 主脚本
```
