# Ollama + Open WebUI 算法验证完整攻略

**作者**：汪亮（bertonwang）  
**邮箱**：<47608843@qq.com>  
**版本**：v1.1 ｜ **最后更新**：2026-11-25

> 转载或引用请保留作者署名与本文链接，欢迎来信交流与勘误。
>

> 本地大模型 · 算法验证平台
>
> 面向 Apple M1 Pro / 32GB 统一内存 · 本机 GPU（Metal）· 开源 GitHub 工程

- 平台：**macOS · Apple Silicon**
- 后端：**Ollama（MIT）**
- 前端：**Open WebUI（MIT）**
- 用途：**本地 LLM 算法验证**

## 目录

1. [01 能力边界](#01-这套组合能验证哪些算法)
2. [02 技术栈分层](#02-技术栈分层请求是怎么走到模型的)
3. [03 硬件预算](#03-硬件预算32gb-能跑什么)
4. [04 安装部署](#04-安装部署五步)
5. [05 模型选型](#05-模型选型推荐中文场景)
6. [06 日常操作](#06-日常操作速查)
7. [07 算法验证](#07-算法验证实操含示例)
8. [08 性能调优](#08-性能调优参数)
9. [09 常见排错](#09-常见排错)
10. [10 进阶扩展](#10-进阶扩展)
11. [11 VS Code 接入本地模型](#11-vs-code-接入本地模型代码分析与写代码实战)
12. [附录 A：更高性能设备可用的开源模型与查询渠道](#附录-a更高性能设备可用的开源模型与查询渠道)

## 01 这套组合能验证哪些算法

结论先说：**Ollama + Open WebUI 是“推理与系统集成”层，不是“训练”层**。M1 Pro 32GB 适合做推理效果验证、RAG/Agent 流程、提示词与量化对比、评测与压测；不适合做全参微调（显存不够，得靠云 GPU 或 MLX LoRA）。

- **✅ 擅长**：LLM 推理、RAG 检索问答、Agent/Function Calling、Prompt 工程、量化与推理速度对比、本地知识库、多模型 A/B 评测、OpenAI 兼容 API 联调
- **⚠️ 能做但受限**：MLX 微调/LoRA、Embedding 与重排器调优、视觉多模态（Qwen-VL/LLaVA）、语音识别（Whisper）
- **❌ 不适合**：全参训练、7B+ 全参微调、70B 级别模型、大规模数据并行、高并发生产服务

### 逐类算法验证清单

#### ① 文本生成 & 推理能力验证

对比不同模型在逻辑推理、代码、数学、长文写作上的表现。

**怎么做：**Open WebUI 里“Workspace → Models”一键切换模型，同一道题跑不同模型，用 Documents 上传题库做批量评测，看输出 + 响应时间。

#### ② RAG 检索增强生成

本地文档问答、知识库召回率/命中率验证，是这套栈的**最强项**。

**怎么做：**Open WebUI 上传 PDF/Word/Markdown → 自动切片 + Embedding → 对话时带 # 引用文档。可调：分块大小、重叠、Embedding 模型、是否带重排。

#### ③ Prompt 工程 & 系统指令

验证不同 Prompt 对输出格式、角色、安全性的影响。

**怎么做：**Open WebUI 的 “Prompts” 存为模板，参数面板调 temperature / top_p / num_ctx，快速 A/B。

#### ④ Function Calling / Tool Use 验证

测模型调用工具、生成 JSON、走 Agent 循环的稳定性。

**怎么做：**用 Open WebUI 的 Tools/函数调用面板，或把 Ollama 当 OpenAI 兼容端点，接 LangChain、LlamaIndex、CrewAI 等框架。

#### ⑤ 量化精度 & 推理性能对比

Q4 / Q5 / Q8 / BF16 量化档的**速度-精度权衡**实验，以及 KV cache 量化。

**怎么做：**Ollama Modelfile 用 FROM 指定量化版本，设 PARAMETER num_ctx / KV 量化，对比 tok/s 与输出质量。

#### ⑥ 多模型评测与压测

自建小评测集，跑多模型打分、延迟分布、吞吐。

**怎么做：**通过 `http://localhost:11434/api/generate` 写脚本循环调用，记录 TTFT（首 token 延迟）、tokens/s、内存压力。

#### ⑦ Embedding & 语义检索

验证向量召回效果、相似度阈值、多语言 Embedding。

**怎么做：**Ollama 自带 nomic-embed-text、mxbai-embed-large，用 API 直接拿向量做余弦相似度实验。

## 02 技术栈分层：请求是怎么走到模型的

这套本地方案是一条四层调用链。**本攻略的介绍对象是第二层 Ollama**（`localhost:11434`）：向上给前端提供 OpenAI 兼容 API，向下调用推理运行时加载 GGUF 权重。理解分层后，排错和替换组件都会更直观。

```text
Open WebUI（前端）
      ↓ HTTP
Ollama (localhost:11434)  ← 介绍对象就是这层
      ↓
llama.cpp / MLX + Metal
      ↓
Qwen3-Coder-30B-A3B-Q4_K_M (GGUF)
```

### 各层职责拆解

#### ① L1 前端 · Open WebUI

浏览器中完成对话、知识库（Documents）、Prompt 模板、工具调用与多用户管理。它负责把用户输入、检索片段和参数组装成请求，通过 HTTP 发给后端，**不参与推理**。

#### ② L2 服务层 · Ollama（本攻略重点）

常驻本机、监听 `localhost:11434`。负责 pull/load/unload 模型、用 Modelfile 固化参数、暴露 `/api/generate` 与 OpenAI 兼容端点，并管理 GPU 内存驻留（`keep_alive`）。后续安装、命令、调优、排错都围绕这一层。

#### ③ L3 推理运行时 · llama.cpp / MLX + Metal

真正的计算层：把权重映射进内存，在 Apple Silicon 上经 Metal 走 GPU。llama.cpp 兼容 GGUF 最全、最稳定；MLX 是 Apple 原生框架，M 系列上通常再快 10–20%。注意 Docker 里的 Ollama 拿不到 Apple GPU（见第 04 章）。

#### ④ L4 权重 · Qwen3-Coder-30B-A3B-Q4_K_M（GGUF）

GGUF 是 llama.cpp 生态的权重容器，Q4_K_M 是 4bit 混合量化。本攻略的代码主力模型是 **Qwen3-Coder-30B**（MoE 架构，30.5B 总参数、激活约 3B），Q4_K_M 权重约 **18GB**：靠 MoE 只激活部分专家，在 32GB 机器上能跑动且保持不错速度。量化档越低越省内存但精度略降；内存有余量可上更高量化档。

### 平替方案特点对比

| 层 | 本方案 | 平替方案 | 特点 | 适合场景 |
| --- | --- | --- | --- | --- |
| L1 前端 | Open WebUI | LobeChat | 界面精致、插件丰富、可聚合多家模型 | 想要更好体验或混用云模型 |
| L1 前端 | Open WebUI | LibreChat | 多后端、登录与工具链完整 | 团队共用、Agent 验证 |
| L1 前端 | Open WebUI | ChatGPT-Next-Web | 轻量、单容器部署 | 低依赖快速体验 |
| L1 前端 | Open WebUI | 直接调 API（curl / 脚本） | 无界面、易脚本化 | 自动化评测与压测 |
| L2 服务 | Ollama | LM Studio | 图形化管理模型，自带本地服务 | 不想用命令行 |
| L2 服务 | Ollama | llama.cpp server | 最贴近底层参数，无模型管理 UI | 极致调参 |
| L2 服务 | Ollama | LocalAI | 多后端、OpenAI 兼容 | 接入既有兼容生态 |
| L3 推理 | llama.cpp + Metal | MLX / mlx-lm | Apple 原生，M 系列通常快 10–20% | 速度优先 |
| L4 权重 | Q4_K_M | Q5_K_M / Q8_0 | 精度更高、体积更大、更慢 | 质量优先，内存有余量 |
| L4 权重 | Qwen3-Coder-30B-A3B MoE | Qwen2.5-14B 稠密 | 稠密档更省内存、更轻量 | 内存吃紧或追求更快响应 |

> **替换原则：**只要上层遵守 OpenAI 兼容 API，L1 与 L2 可以独立替换；L3/L4 决定速度与质量，换量化档或后端时保持 `num_ctx` 等参数一致，才能做公平对比。

## 03 硬件预算：32GB 能跑什么

M1 Pro 的统一内存里，GPU 实际可用约 **22–24GB**（macOS 默认 wire limit 约 70–75%），其余被系统与应用占用。这是选择模型的关键。

| 模型规模 | 量化档 | 权重占用 | 推荐 ctx | 适合做什么 |
| --- | --- | --- | --- | --- |
| 7B / 8B | BF16 / Q8 | ~9–14GB | 32K | 轻量快速，留足余量给 IDE/浏览器 |
| 14B 稠密 | Q4_K_M | ~8–11GB | 8–32K | 性价比档，中文/代码够用；内存吃紧时的回退选择 |
| **30B-A3B MoE（Qwen3-Coder）** | **Q4_K_M** | **~18GB** | **8–32K** | **本攻略代码主力**：激活参数小，32GB 可跑，速度质量均衡 |
| 27B / 32B 稠密 | Q4_K_M | ~16–20GB | 8K | 能跑，长上下文会 swap，速度掉档 |
| 70B | — | >32GB | — | 必走 swap，本地验证不推荐 |

> 📌 **关于 30B MoE 的上下文：**Qwen3-Coder-30B 原生支持最高 256K 上下文，但 32GB 内存下**实际建议设 `num_ctx` 8192–32768**。KV cache 随上下文线性增长，盲目开满会触发 swap；代码分析场景 32K 已足够覆盖多数工程文件。

> ⚠️ **观察内存压力：**活动监视器出现“内存压力变黄”就降模型或降 ctx。GPU 一旦 swap 到 SSD，速度会从 30+ tok/s 掉到个位数，且伤固态硬盘。

## 04 安装部署（五步）

### 步骤 1：装 Ollama（原生，别用 Docker）

> ✅ **关键：**Docker Desktop for Mac 跑在 Linux VM 里，**拿不到 Apple GPU**，只能用 CPU。Ollama 必须装原生 macOS 版。

```bash
# 方式 A：Homebrew（推荐，方便升级）
brew install ollama
brew services start ollama   # 启动后台服务
brew services stop ollama    # 停止后台服务
brew services restart ollama # 重启后台服务
brew services list           # 查看服务状态

# 方式 B：官网下载 .dmg 安装包
# https://ollama.com/download/mac → 拖进 Applications

# 验证
ollama --version
ollama serve   # 前台运行，看日志；后台用 brew services
```

装好后默认监听 `http://localhost:11434`，浏览器打开可看到 `Ollama is running`。

### 步骤 2：拉取模型

```bash
# 中文通用
ollama pull qwen2.5:14b
# 代码验证（本攻略主力：30B MoE，约 18GB）
ollama pull qwen3-coder:30b
# 推理链 / 思维链
ollama pull deepseek-r1:14b
# 小模型快速交互
ollama pull llama3.2:8b
# Embedding 模型（RAG 用）
ollama pull nomic-embed-text
ollama pull mxbai-embed-large
```

### 步骤 3：装 Open WebUI（pip，别塞 Docker）

```bash
# 推荐用 pipx 隔离环境
brew install pipx
pipx ensurepath

# 指定 Python 版本安装（见下方说明）
pipx install --python 3.12 open-webui
# 或用完整路径：
# pipx install --python /Users/bert/.local/bin/python3.12 open-webui

# 启动（浏览器开 http://localhost:8080）
open-webui serve

# 首启会下载 Embedding 模型，想秒起：
OFFLINE_MODE=true open-webui serve
```

> 💡 **名词解释 — pipx 与 pip 的区别：**`pip` 是**包管理器**，把库装进当前 Python 环境；`pipx` 是**应用安装器**，为每个命令行应用（如 open-webui、black、yt-dlp）自动创建独立 venv，避免不同应用的依赖版本互相冲突，且能一键干净卸载。装 open-webui 这类**带一堆依赖、可直接运行的应用**，用 pipx 更合适。
>
> 💡 **名词解释 — pipx 与 conda：**`conda` 是跨语言的**环境与包管理器**，能装 Python/R/C++ 库及 CUDA 等系统依赖，适合搭建数据科学整套环境（如本机 Miniconda）；`pipx` 只专注装 Python 命令行应用，一个应用一个 venv，即装即用。两者互补：项目开发环境用 conda，全局命令行工具用 pipx。
>
> 💡 **名词解释 — pipx 与 uv：**`uv` 是 Rust 写的**全能 Python 工具链**，覆盖包管理（`uv pip`）、项目管理（`uv run`）、Python 版本管理（`uv python`）、应用安装（`uv tool`）四大块，速度比传统工具快 10–100 倍。`uv tool install --python 3.12 open-webui` 与 pipx 几乎等价；而且 pipx 1.18 本身就**以 uv 为安装后端**（`pipx environment` 可见 `PIPX_RESOLVED_BACKEND=uv`），所以二者并非对手，pipx 是站在 uv 肩膀上的轻量封装。
>
> 💡 **`uv python list` 为什么能看到所有 Python 版本？**它列的是**已安装 + 官方可下载**的合集，而非仅 PATH 里的：
> - **带具体路径的行**（如 `/opt/homebrew/bin/python3.15`、`/usr/bin/python3`、Miniconda 的 `python3.13`、uv 自管的 `~/.local/share/uv/python/...`）：uv 会主动扫描各标准安装位置，并解析软链，所以散落在 Homebrew / conda / 系统 / uv 各处的 Python 都能汇总显示。用 `--only-installed` 可只看这部分。
> - **标 `<download available>` 的行**（如 3.14.7、3.11.16、PyPy、GraalPy）：来自 uv 内置的 **python-build-standalone 发行清单**，列出官方提供预编译包、可一键下载的版本，`uv python install 3.12` 即会下载到 `~/.local/share/uv/python/`。
> - 因此它既是"本机 Python 盘点工具"，也是"可安装版本目录"；排查多版本冲突时，用它比逐个 `python3.x --version` 高效得多。

> ⚠️ **务必指定 Python 版本，否则安装失败：**
> >
> > **报错：**直接 `pipx install open-webui` 时，若默认解释器为 Python 3.15，会报 `No solution found when resolving dependencies ... onnxruntime has no wheels with a matching Python ABI tag (e.g., cp315)`。
> >
> > **原因：**open-webui（当前最新 0.13.4）要求 `Python >=3.11,<3.13`，依赖 `onnxruntime==1.26.0` 没有 cp315 的 wheel。
> >
> > **默认版本从哪来？**这不是用户配置的，而是 pipx 的自动推导：
> > - Homebrew 安装的 pipx，其 shebang 指向 `/opt/homebrew/Cellar/pipx/<版本>/libexec/bin/python`
> > - 该 python 软链到 Homebrew 的 `python@3.15`
> > - 用户既未设 `PIPX_DEFAULT_PYTHON`，也没有 `pipx.toml`，于是 pipx 拿**自身解释器**当默认值
> > - 用 `pipx environment` 可验证：`PIPX_DEFAULT_PYTHON=/opt/homebrew/opt/python@3.15/bin/python3.15`（位于 Derived values 段，说明是推导值而非用户设置）
> >
> > **修正优先级：**`--python` 参数 > `PIPX_DEFAULT_PYTHON` 环境变量 > `pipx.toml` > pipx 自身解释器。若想永久修复，在 `~/.zshrc` 加：`export PIPX_DEFAULT_PYTHON=/Users/bert/.local/bin/python3.12`。

> 💡 **名词解释 — shebang：**中文常译"释伴"或"解释器声明"，指脚本文件第一行的 `#!...` 特殊注释（如 `#!/bin/bash`），它告诉操作系统**用哪个解释器来执行这个脚本**。pipx 本身就是一个 Python 脚本，其 shebang 写死了 Python 路径，因此运行时绑定了特定版本的解释器。

也可用桌面版：https://github.com/open-webui/open-webui/releases 下载 Open WebUI Desktop（原生 arm64 安装包，开箱即用）。

### 步骤 4：连接 Ollama

Open WebUI 通常**自动发现**本机 Ollama。若没识别：

```bash
# 显式指定 Ollama 地址
export OLLAMA_BASE_URL=http://localhost:11434
open-webui serve
```

Web 端：**设置 → 连接**，确认 Ollama API 为 `http://localhost:11434`，点“刷新”拉取模型列表。

### 步骤 5：首次使用

- 注册第一个账号即**管理员**，记下密码。
- **Workspace → Models**：看到刚 pull 的模型，可在线下载更多。
- **Documents**：上传文档建知识库，对话时带 # 引用。
- **Settings → General**：默认模型、语言（中文）、响应速度档位。

## 05 模型选型推荐（中文场景）

| 用途 | 推荐 | 命令 | 说明 |
| --- | --- | --- | --- |
| **代码主力（本攻略）** | **Qwen3-Coder 30B** | `ollama pull qwen3-coder:30b` | **MoE 30B-A3B，代码验证首选；约 18GB，256K 上下文原生支持** |
| 中文通用备用 | Qwen2.5 14B | `ollama pull qwen2.5:14b` | 指令遵循、长文、工具调用均衡；内存吃紧时可回退 |
| 推理链 | DeepSeek-R1 14B | `ollama pull deepseek-r1:14b` | 显式思维链，慢但可解释 |
| 轻量快速 | Llama 3.2 8B | `ollama pull llama3.2:8b` | 交互延迟低，适合当默认 |
| RAG Embedding | nomic-embed-text | `ollama pull nomic-embed-text` | Open WebUI 默认，效果好 |

> 💡 **为何选 Qwen3-Coder 30B 作代码主力：**它是 MoE 架构（总参数 30.5B、激活约 3B），代码能力显著强于 Qwen2.5-Coder 14B，同时靠"稀疏激活"把请求时的计算量控制在接近 3B 模型的水平，32GB 机器可跑。代价是权重占约 18GB，需给 KV cache 和系统留足余量。

## 06 日常操作速查

### 命令行（Ollama）

```bash
ollama list                 # 已下载模型
ollama pull <name>          # 下载
ollama run <name>           # 命令行对话
ollama rm <name>            # 删除
ollama ps                   # 查看运行中模型
ollama stop <name>          # 卸载模型释放内存
ollama show <name>          # 模型信息
ollama cp <src> <dst>      # 复制（做实验分支）
```

### 后台服务管理（Homebrew 安装时）

```bash
brew services start ollama   # 启动
brew services stop ollama    # 停止
brew services restart ollama # 重启
brew services list           # 查看状态
```

### 自定义模型（Modelfile）

```text
# 新建文件 myqwen.Modelfile
FROM qwen2.5:14b
PARAMETER temperature 0.3
PARAMETER num_ctx 8192
PARAMETER num_thread 8
SYSTEM "你是算法验证助手，回答用中文，代码给出注释。"
# 构建
ollama create myqwen -f myqwen.Modelfile
```

### Open WebUI 关键入口

- **对话页**：选模型、调参、带文档引用、联网搜索开关。
- **Workspace → Models**：下载/删除模型，编辑参数。
- **Workspace → Documents**：上传文档建知识库集合。
- **Workspace → Prompts**：保存 Prompt 模板。
- **Workspace → Tools**：函数调用 / MCP 工具。
- **管理员面板**：用户、模型权限、外部连接。

## 07 算法验证实操（含示例）

### 7.1 RAG 召回验证

> **目标：**验证本地知识库的召回率与回答准确性。
>
> **步骤：**上传 5–10 份文档 → 建知识库集合 → 用带 # 引用的方式提问 → 检查回答是否引用了正确片段 → 对比“无 RAG”与“有 RAG”的差异。

```text
# 可调参数（管理员面板）
# 分块大小 chunk_size、分块重叠 chunk_overlap
# Embedding 模型、是否启用重排器 Reranker
# 检索 top_k、相似度阈值
```

### 7.2 量化精度对比实验

```text
# 对比 Q4 vs Q8 同模型
ollama pull qwen2.5:14b-instruct-q4_K_M
ollama pull qwen2.5:14b-instruct-q8_0

# 各自建 Modelfile，ctx 保持一致
FROM qwen2.5:14b-instruct-q4_K_M
PARAMETER num_ctx 4096
PARAMETER temperature 0.0    # 关随机，保证可复现
```

**评测指标：**同一道题的输出一致性、事实错误率、tokens/s、内存峰值。建议跑 20 题小集取平均。

### 7.3 API 压测脚本（测 TTFT 与吞吐）

```python
# benchmark.py
import time, requests, statistics
URL = "http://localhost:11434/api/generate"
PAYLOAD = {"model":"qwen2.5:14b","prompt":"用三句话解释 Transformer 注意力机制",
           "stream":True,"options":{"num_ctx":4096}}

ttfts, speeds = [], []
for _ in range(10):
    t0 = time.time(); first = False; n = 0
    with requests.post(URL, json=PAYLOAD, stream=True) as r:
        for line in r.iter_lines():
            if line:
                if not first: ttfts.append(time.time()-t0); first=True; t1=time.time()
                n += 1
    speeds.append(n / max(time.time()-t1, 0.01))
print(f"TTFT 均值: {statistics.mean(ttfts)*1000:.0f} ms")
print(f"吞吐均值: {statistics.mean(speeds):.1f} tok/s")
```

### 7.4 Function Calling 验证

```text
# 用 OpenAI 兼容接口接任意框架
export OPENAI_BASE_URL=http://localhost:11434/v1
export OPENAI_API_KEY=ollama   # 任意非空字符串即可

# 在 Python 里
from openai import OpenAI
client = OpenAI(base_url="http://localhost:11434/v1", api_key="ollama")
r = client.chat.completions.create(
    model="qwen2.5:14b",
    messages=[{"role":"user","content":"深圳今天天气怎么样？"}],
    tools=[{"type":"function","function":{
        "name":"get_weather",
        "parameters":{"type":"object","properties":{"city":{"type":"string"}},
                      "required":["city"]}}}]
)
print(r.choices[0].message.tool_calls)
```

### 7.5 自建小评测集

- 建 `eval.jsonl`：每行 `{"q":"...","expect":"..."}`。
- 循环调用 API，记录模型输出、耗时、token 数。
- 用规则匹配或让大模型当裁判（LLM-as-a-Judge）打分。
- 多模型结果汇总成 CSV，画对比表。

## 08 性能调优参数

| 参数 | 作用 | 32GB 建议 |
| --- | --- | --- |
| `num_ctx` | 上下文窗口 | 14B 用 8192；32B 锁 4096–8192 |
| `num_thread` | CPU 线程数 | 默认即可，M1 Pro 通常 8–10 |
| `num_gpu` | GPU 层数 | Ollama 自动，Apple Silicon 默认全上 |
| `temperature` | 随机性 | 评测 0.0；创作 0.7–0.9 |
| `top_p` / `top_k` | 采样 | 0.9 / 40 |
| `keep_alive` | 模型驻留内存时间 | 0 = 用完即卸载；-1 = 常驻 |
| `use_mmap` | 内存映射 | 默认 true，大文件友好 |
| `kv_cache` 量化 | 降低 KV 占用 | 长上下文用 q8_0 |

```bash
# 临时调大可用 GPU 内存上限（重启失效，别设太满，留 6GB 给系统）
sudo sysctl iogpu.wired_limit_mb=26000
```

## 09 常见排错

| 现象 | 原因 / 解决 |
| --- | --- |
| 跑得很慢，GPU 占用低 | Ollama 在 Docker 里 → 改用原生安装 |
| Open WebUI 看不到模型 | 检查 `OLLAMA_BASE_URL`、`localhost:11434` 可达、点连接页刷新 |
| 内存压力变黄/变红 | 降模型档位（14B→8B）或降 num_ctx，不要硬扛 |
| 输出乱码/英文 | 在 Modelfile 加 SYSTEM 中文指令，或换中文更强的模型 |
| 首次启动卡住 | 在下载 Embedding 模型，设 `OFFLINE_MODE=true` 或耐心等 |
| API 报 connection refused | `ollama serve` 没起，或 `brew services list` 检查 |
| RAG 召回不准 | 调小分块、增大重叠、换更好的 Embedding、加 Reranker |
| 想更快跑 14B+ | 试 MLX 后端：`pip install mlx-lm`，比 llama.cpp/GGUF 快 10–20% |

## 10 进阶扩展

- **多模态：**`ollama pull llama3.2-vision` 或 Qwen-VL，做图像问答验证。
- **语音：**Whisper + `faster-whisper` 跑本地语音识别。
- **微调：**32GB 可跑 MLX LoRA 小模型微调，全参微调得上云 GPU。
- **一站式栈：**clone `mikeydiamonds/macOS-AI` 或 `Osmantic/ODS`，脚本起 Open WebUI + 搜索 + 向量库 + 工作流（Ollama 仍走原生）。
- **换前端：**LibreChat、ChatGPT-Next-Web、KoboldCpp 都能指向 `localhost:11434/v1`。

## 11 VS Code 接入本地模型：代码分析与写代码实战

前面各章以 Open WebUI 作为交互前端。若主要目的是**写代码、分析本地工程**，更顺手的方式是把 VS Code 直接接到 Ollama——IDE 里补全、问答、改代码都在一个界面完成。

### 11.1 需要先停掉 Open WebUI 吗？

**不需要，两者可以完全并存。**理解这一点只要看清楚调用关系：

```
Open WebUI (localhost:8080) ─┐
                             ├─→ Ollama (localhost:11434) → qwen3-coder:30b
VS Code + Continue 插件 ─────┘
```

- Ollama 是**后端服务**，Open WebUI 和 Continue 只是两个**并列的客户端**，都通过 HTTP 调 Ollama 的 API。
- 只要 `ollama serve`（或 `brew services`）在跑，两个前端随时可连，互不冲突。
- **内存不会翻倍**：同一个模型（`qwen3-coder:30b`）只会被 Ollama 加载一份到 GPU/内存，两个客户端共享；只有同时发请求才会排队等待。

> ✅ **结论：**不必 `stop open-webui`。想同时用浏览器问答和 IDE 写代码就都开着；想省资源，停掉 Open WebUI 进程（`open-webui serve` 所在终端 Ctrl+C，或 `brew services stop open-webui`）也不影响 VS Code 调用 Ollama。

### 11.2 只用 VS Code + Ollama 的最小链路

如果**完全不需要 Open WebUI**，最精简的组合只有三层：

```
VS Code (Continue 插件) → Ollama 服务 → qwen3-coder:30b
```

部署步骤：

**① 确认 Ollama 服务在跑，且模型已就位**

```bash
ollama serve                       # 已在跑可跳过；或用 brew services start ollama
ollama list                        # 确认有 qwen3-coder:30b
curl http://localhost:11434/api/version   # 应返回 {"version":"..."}
```

**② （可选）用 Modelfile 固化参数与中文指令**

Qwen3-Coder-30B 原生支持 256K 上下文、无需靠 Modelfile 调大；但 32GB 内存下建议把 `num_ctx` 收到 8–32K，避免 KV cache 挤占内存触发 swap。用 Modelfile 固化推荐参数与中文指令：

```bash
cat > qwen3-coder-code.Modelfile <<'EOF'
FROM qwen3-coder:30b
PARAMETER num_ctx 32768
PARAMETER temperature 0.2
PARAMETER top_p 0.8
SYSTEM "你是资深代码助手。回答用中文，代码给出注释。分析时先给结论再给依据，指出潜在 bug 与改进点。请严格基于给定上下文回答，不要臆造。"
EOF
ollama create qwen3-coder-code -f qwen3-coder-code.Modelfile
```

**③ 安装 Continue 插件**

- 打开 VS Code → 左侧 Extensions（扩展）→ 搜索 `Continue` → 安装（开发者 **Continue.dev**）
- 装完左侧活动栏出现 Continue 图标

> 若终端想用 `code` 命令而提示 command not found（如 VS Code 装在非标准位置），把实际路径加入 `~/.zshrc`：
> ```bash
> export PATH="/Applications/Visual Studio Code.app/Contents/Resources/app/bin:$PATH"
> ```
> 路径按你的实际安装位置调整，之后可用 `code --install-extension Continue.continue` 命令行安装。

**④ 配置 Continue 连接 Ollama**

Continue 新版本用 `~/.continue/config.yaml`（以下为按角色分工的完整示例）：

```yaml
name: Main Config
version: 1.0.0
schema: v1
models:
  # Chat / 编辑主力：30B 代码模型
  - name: qwen3-coder:30b
    provider: ollama
    model: qwen3-coder:30b         # 与 ollama list 里的名字完全一致
    apiBase: http://localhost:11434
    roles: [chat, edit, apply, summarize]

  # Chat 备用：通用 14B（内存吃紧时可切到此模型）
  - name: qwen2.5:14b
    provider: ollama
    model: qwen2.5:14b
    apiBase: http://localhost:11434
    roles: [chat, summarize]

  # @codebase 全库索引
  - name: nomic-embed-text
    provider: ollama
    model: nomic-embed-text:latest
    apiBase: http://localhost:11434
    roles: [embed]
```

若用第 ② 步的专用模型，把 `name` 和 `model` 改为 `qwen3-coder-code`。老版本用 `~/.continue/config.json`：

```json
{
  "models": [{
    "title": "Qwen3-Coder 30B",
    "provider": "ollama",
    "model": "qwen3-coder:30b"
  }]
}
```

> ⚠️ **两个常见坑（实测）：**
> 1. **Chat 下拉框只显示带 `chat` 角色的模型**——`nomic-embed-text` 配 `roles: [embed]`，不会出现在下拉框里，它只在 `@codebase` 时幕后工作，属正常现象。
> 2. **别在 Onboarding 引导页点 Connect**——该页的三个模型（`llama3.1:8b`、`qwen2.5-coder:1.5b-base`、`nomic-embed-text`）是硬编码的，点 Connect 会把它们写回 `config.yaml`，造成"没装的模型却出现在下拉框"。直接关掉引导页即可。

**⑤ 验证**

用 VS Code 打开任意工程目录 → 点左侧 Continue 图标 → 输入"解释当前打开文件的结构"。能看到流式输出即表示接通。

### 11.3 Continue 常用能力

| 操作 | 用途 |
| --- | --- |
| 聊天框直接问 | 代码解释、写新代码、技术方案讨论 |
| 选中代码 → Ask Continue | 针对选中片段提问、找 bug |
| `@codebase` | 索引整个工程后做跨文件问答 |
| Edit / Apply 模式 | 描述需求，让模型直接改代码 |
| Tab 补全 | 行内代码补全（需模型支持 FIM） |

> ⚠️ **能力边界：**Qwen3-Coder-30B 做单文件分析、函数级改写、代码解释都很顺手，MoE 架构配合工具调用（tools）能力，比 14B 更适合 Agent 类任务；但**超大规模多步骤任务**（自动跨几十个文件重构、长链条规划）仍不及云端旗舰模型，这类场景建议换云模型或更大参数档。

### 11.4 接入方式横向对比

| 方式 | 适合场景 | 依赖 |
| --- | --- | --- |
| Open WebUI（第 04 章） | 浏览器问答、RAG 知识库、多模型 A/B | Ollama + Open WebUI |
| **VS Code + Continue（本章）** | IDE 内写代码、补全、分析本地工程 | Ollama + VS Code 插件 |
| Aider（CLI） | 终端里让 AI 直接改代码、自动 git commit | `pipx install aider-chat` |
| Cline / Roo Code（插件） | Agent 式多文件改动、自动执行命令 | VS Code 插件 + OpenAI 兼容端点 |

四者的后端都可以是同一个 Ollama，按需切换前端即可，模型只需加载一份。

---

> **一句话总结：**M1 Pro 32GB 个人验证 = Ollama 原生 + Open WebUI(pip)，代码主力用 Qwen3-Coder-30B（MoE，约 18GB），通用备用 Qwen2.5-14B，32B 稠密只做短上下文；要速度补 mlx-lm，要训练上云；写代码则把 VS Code + Continue 直接接到 Ollama，无需停 Open WebUI。
>
> 文档基于 Ollama / Open WebUI 官方开源仓库整理，命令请以各自最新版本文档为准。

## 附录 A：更高性能设备可用的开源模型与查询渠道

本文推荐的模型（代码主力 Qwen3-Coder-30B-A3B、通用备用 Qwen2.5-14B 等）是按 **M1 Pro / 32GB** 这台机器的内存与 Metal 带宽选的。若换成更强设备（更大统一内存的 Mac、或多卡 NVIDIA 工作站），可解锁的开源模型范围会大很多。

### A.1 先估算：你的设备能跑多大的模型

选型前先算内存账，避免盲目 pull 大模型：

| 设备内存 | 可跑规模（Q4 量化） | 说明 |
| --- | --- | --- |
| 32GB（本文基准） | 30B MoE（如 Qwen3-Coder，约 18GB）/ 14B 稠密 | 30B MoE 作主力需留足 ctx 与系统余量 |
| 64GB | 32B 稠密 / 70B Q4（勉强） | 70B 需降 ctx，避免 swap |
| 128GB | 70B Q4 / 120B MoE | 接近满血推理体验 |
| 192GB+ / 多卡 GPU | 180B+ MoE、671B 满血 | 需专业硬件与并行策略 |

粗略公式：**Q4 量化下，权重占用 ≈ 参数量(B) × 0.55 GB**，再预留 20–30% 给 KV cache 和系统。MoE 模型（如 A3B）只激活部分参数，同样内存能跑更大的总参数量。

验证命令：
```bash
ollama pull <模型名>    # 看下载体积
ollama ps               # 运行时看实际内存占用
```

### A.2 更强设备上的候选开源模型

以下均来自 Ollama 官方模型库（`ollama.com/library`），可用 `ollama pull <名称>:<tag>` 直接拉取。

#### 通用对话 / 推理

| 模型 | 可用规模 | 特点 | 适合设备 |
| --- | --- | --- | --- |
| `qwen3.5` | 4B / 9B / 27B / 35B / 122B / 235B / 397B | 通义千问新一代，覆盖极大参数跨度，长的 397B 属 MoE | 64GB+ 起，大规格需 128GB+ |
| `deepseek-v3.1` | 4B / 671B | DeepSeek 新一代，671B 为满血 MoE | 671B 需 192GB+ 或多卡 |
| `deepseek-r1` | 7B / 14B / 32B / 70B / 671B | 显式思维链，强推理 | 70B 需 64GB+ |
| `llama3.3` | 70B | Meta 旗舰稠密模型，生态最全 | 64GB+ |
| `goliath` | 70B/120B 级别 | 大模型合并模型 | 128GB+ |
| `command-a` / `command-r-plus` | 百亿级 | Cohere 企业级模型，工具调用强 | 64GB+ |

#### 代码专用

| 模型 | 可用规模 | 特点 | 适合设备 |
| --- | --- | --- | --- |
| `qwen3-coder:30b` | 30B-A3B MoE（约 18GB） | **本文代码主力**，Qwen 最新代码模型，Agent / 工具调用强，原生 256K 上下文 | 32GB 可跑，64GB+ 更从容 |
| `qwen3-coder-next` | 大参数 MoE | 新一代代码模型 | 128GB+ 体验更好 |
| `deepseek-coder-v2` | 16B / 236B（MoE） | 236B 激活参数小，128GB 可跑 | 128GB+ |
| `codeqwen` / `codegeex4` | 多档 | 中文代码场景备选 | 32GB+ |
| `starcoder2` / `codestral` | 中大档 | 多语言代码补全 | 32GB+ |

#### 超长上下文 / 其他

| 模型 | 特点 | 备注 |
| --- | --- | --- |
| `yarn-llama2` / `yarn-mistral` | 超长上下文（YaRN 扩展） | 长文档分析场景 |
| `qwen3-vl` / `qwen2.5vl` | 视觉语言多模态 | 图像问答、OCR |
| `deepseek-ocr` | 专用 OCR 模型 | 文档结构化提取 |
| `bge-m3` / `qwen3-embedding` | Embedding 模型 | RAG 检索增强 |

> ⚠️ **注意：**上表的"可用规模"来自官方库当前 tag，模型迭代很快，**拉取前务必以官方页面为准**；同一模型名下的 tag 会随时增加或下线。

### A.3 从哪里查最新模型（权威渠道）

| 渠道 | 地址 / 命令 | 用途 |
| --- | --- | --- |
| **Ollama 官方模型库** | <https://ollama.com/library> | 最权威；每个模型页有全部 tag、参数量、体积、许可证 |
| **Ollama 官方搜索** | <https://ollama.com/search> | 按关键词找模型（如 `70b`、`coder`、`vl`） |
| **模型详情页** | `https://ollama.com/library/<模型名>` | 查看 tag 列表、`ollama pull` 命令、系统提示词示例 |
| **Hugging Face** | <https://huggingface.co/models?library=gguf> | GGUF 格式模型源头，可按参数量/量化筛选 |
| **本地命令** | `ollama list` | 看本机已装模型 |
| **本地查看** | `ollama show <模型名>` | 看已装模型的参数量、上下文、许可证等详情 |

典型查询流程：

```bash
# 1. 官网找模型名，例如 qwen3.5
# 2. 看该模型页确认有哪些 tag（如 122b、235b）
# 3. 按内存选一个拉取
ollama pull qwen3.5:122b

# 4. 查看体积与运行占用
ollama list
ollama run qwen3.5:122b
ollama ps
```

### A.4 选型建议

- **内存优先**：先用 `ollama pull` 看下载体积，体积 ≈ 运行时权重占用；超出物理内存就会 swap 到磁盘，速度从几十 tok/s 掉到个位数。
- **MoE 优先**：同等内存下，MoE（如 `30B-A3B`、`236B-A16B`）比同总参数量的稠密模型更快，因为只激活部分专家。
- **上下文要留余量**：`num_ctx` 越大 KV cache 越大，长上下文场景要在模型规模和 ctx 之间权衡。
- **先在云上试**：超大模型（70B+）本地拉取前，可先用云 API 验证任务是否真的需要该规模，避免下载几百 GB 后才发现用不上。
