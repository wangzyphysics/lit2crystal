# ARGENT — 基于 LLM 的高压相结构文献挖掘与重建系统

> 本文档记录了关于 "从 arXiv / 期刊文献中自动提取高压相结构信息并重建为晶体结构文件" 这一想法的讨论、技术方案与实施计划。所有决策和设计以讨论为准，代码实现随迭代更新。

---

## 1. 目标

构建一个由大语言模型（Claude / Codex 等）驱动，通过 MCP server + Skill 协同工作的 pipeline，完成：

1. 从 arXiv / 期刊 PDF 中检索、下载文献。
2. 粗筛：判定是否与"高压 (> 1 GPa)"相关。
3. 细筛：是否含 **高压结构预测**（CALYPSO / USPEX / AIRSS 等）或 **实验报告的新相结构**。
4. 抽取结构信息：
   - 空间群 + 晶格参数 + Wyckoff 位点 + 原子坐标
   - 或结构原型（bcc / fcc / B1 / A15 / Cmcm-type …）
   - 或直接附带的 CIF / POSCAR（多见于 Supplementary Information）
5. 重建为标准结构文件（`.cif` / `POSCAR` / `.vasp` …）。
6. 自动校验 + 人工复核 + 去重入库。

最终产出：一个可检索的 **高压相结构数据库**（结构 + 压强 + 体系 + 文献来源 + 置信度）。

---

## 2. 整体架构

```
┌─────────────────┐    ┌────────────────┐    ┌─────────────────┐
│  文献检索/下载   │ →  │  PDF 结构化解析 │ →  │ 粗筛：高压相关？ │
│ arXiv / DOI /SI │    │ Nougat/MinerU  │    │  Claude Haiku   │
└─────────────────┘    └────────────────┘    └─────────────────┘
                                                       │
                                                       ▼
┌──────────────────┐   ┌────────────────┐    ┌─────────────────┐
│  结构文件输出     │ ← │  结构构建+验证  │ ← │ 细筛+信息抽取    │
│  CIF / POSCAR    │   │  pymatgen/spglib│    │ 结构化 schema   │
└──────────────────┘   └────────────────┘    └─────────────────┘
        │                      │
        ▼                      ▼
┌──────────────────────────────────────────┐
│  结构库（去重 / 元数据 / 指纹 / 置信度）   │
└──────────────────────────────────────────┘
```

组件形态建议：
- **MCP Server**：需要外部资源或有状态的工具（arxiv 检索、PDF 解析、pymatgen 建构、MLIP 验证）。
- **Skill**：固定的 prompt 模板（高压粗筛、schema-constrained 结构抽取、原型映射）。
- **协调层**：由 LLM 读取 skill 指令，调用 MCP 工具，输出中间 JSON 和最终结构文件。

---

## 3. 模块详细设计

### 3.1 文献检索与下载
**优先级（Round 2 修订）：自有文献库 > 期刊 PDF（含 SI） > arXiv**
理由：arXiv 没有附件系统（ancillary files 覆盖率低），而高压结构信息主要在 SI 里，所以期刊是主战场。

- **自有文献库**（第一优先）：
  - 本地目录 / Zotero 导出 / 组内积累的 PDF + SI
  - 要求：每篇有 DOI + 正文 PDF +（如有）SI PDF / ZIP
  - 接口：`ingest_local_library(path) -> [paper_meta]`
- **期刊批量下载**（第二优先）：
  - CALYPSO 课题组公开文献页、组内共享仓库
  - sci-hub（注意合规与法律风险，仅用于已订阅或个人学习场景；生产环境需走正规订阅）
  - Crossref + Unpaywall 拿 OA 版本
  - APS TDM API / Elsevier TDM 走合规渠道
- **SI (Supplementary Information)**：**这是主战场**，必须专门抓：
  - 期刊 SI 链接通常在文章 landing page 的 "Supplementary" 区块，需要 HTML 解析
  - 常见格式：PDF / ZIP（内含 .cif / .docx / .xlsx / POSCAR 文本）
  - SI 中的 .cif / POSCAR **应单独保存、单独解析**，不走 PDF pipeline
- **arXiv**（第三优先，作为新文献增量补充）：
  - 分类：`cond-mat.mtrl-sci`, `cond-mat.supr-con`, `cond-mat.str-el`
  - 关键词：`high pressure`, `GPa`, `Mbar`, `diamond anvil cell`, `phase transition`, `CALYPSO`, `USPEX`, `AIRSS`, `crystal structure prediction`, `hydride`, `superhydride`
  - `ancillary_files` 偶尔有 CIF，要抓

### 3.2 PDF 结构化解析
目标：将 PDF 转为结构化 JSON（段落 / 表格 / 公式 / 图注 / 引用 / SI 块），供下游 LLM 读取。
- **推荐**：`Nougat` (Meta) 或 `MinerU`（上海 AI Lab）——双栏、公式、表格都处理得不错。
- **次选**：`marker`, `GROBID`（偏 bibliographic）。
- **兜底**：`pymupdf` / `pdfplumber` 做纯文本。
- 输出 schema：
  ```json
  {
    "doi": "...",
    "arxiv_id": "...",
    "title": "...",
    "sections": [{"name":"Abstract","text":"..."}, ...],
    "tables": [{"caption":"...","rows":[[...], ...],"location":"main|SI"}],
    "figures": [{"caption":"...","location":"..."}],
    "si_path": "..."
  }
  ```

### 3.3 粗筛（高压相关性）
- Claude Haiku 或更小模型 zero-shot 分类，大规模扫描便宜。
- 输出：
  ```json
  {"is_high_pressure": true, "pressure_GPa": [50, 300], "system": "LaH10",
   "relevance_reason": "...", "confidence": 0.92}
  ```

### 3.4 细筛（结构预测 / 新相结构）
信号：
- 方法关键词：CALYPSO / USPEX / AIRSS / XtalOpt / evolutionary / random structure search / particle swarm
- 结果关键词：predicted structure, newly identified phase, space group, Wyckoff, superhydride, metastable
- 实验关键词：DAC + XRD refinement, Rietveld, Le Bail
- 输出标签：`{theory_predicted: bool, experimentally_confirmed: bool, ...}`

### 3.5 结构信息抽取（pipeline 最关键环节）

输入：论文 JSON（优先 SI 的表格 + 正文结构描述章节）
输出：严格 schema（pydantic 强约束），示例：

```python
class HPStructure(BaseModel):
    composition: str                  # e.g. "LaH10"
    pressure_GPa: float | tuple[float, float]
    temperature_K: float | None
    space_group: str | int            # Fm-3m 或 225
    lattice: Lattice                  # a,b,c,alpha,beta,gamma (Å, deg)
    wyckoff_sites: list[WyckoffSite] | None
    prototype: str | None             # bcc / B1 / NaCl-type / A15 …
    pearson_symbol: str | None        # cF4, hP2 …
    z: int | None
    raw_cif: str | None               # 若 SI 里直接给了
    raw_poscar: str | None            # 若 SI 里直接贴了 POSCAR
    external_db_id: str | None        # e.g. "CCDC 1234567", "ICSD 12345"
    external_repo_url: str | None     # GitHub / Zenodo / figshare
    source: Source                    # doi, table_id, page
    extraction_confidence: float
    extractor_notes: str
    # Round 2：性质信息作为次要字段，一次抽取更省事
    properties: Properties | None     # 见下

class Properties(BaseModel):
    # 能量类
    enthalpy_eV_per_atom: float | None
    formation_enthalpy_eV_per_atom: float | None
    # 动力学类
    phonon_stable: bool | None
    imaginary_freq_present: bool | None
    # 超导/电子类（高压文献常见）
    Tc_K: float | None
    band_gap_eV: float | None
    is_metal: bool | None
    # 其它
    equation_of_state: str | None     # BM3 / Vinet / Murnaghan + params
```

表达形式 → 重建路径（Round 2 扩展，注意远不止 CIF + Wyckoff + 原型三种）：

| 表达形式 | 示例 | 重建方式 | 预期占比 |
|---|---|---|---|
| 完整 CIF 文件 | SI 附件 `.cif` | 直接读取，pymatgen 解析 | 高 |
| POSCAR / VASP 文本直贴 | SI 里粘贴 `POSCAR\n1.0\n a b c ...` | 正则定位 + ASE/pymatgen 解析 | 高（CALYPSO/USPEX 系论文常见）|
| SI 里的表格 Wyckoff | `Table S2: atom / x / y / z / occ` | 表格 JSON → LLM → schema | 中高 |
| 空间群 + 晶格 + 坐标（正文） | `Pm-3m, a=3.21 Å, H@1a (0,0,0)` | LLM 抽取 → `Structure.from_spacegroup` | 中 |
| 原型名 | `B1 (NaCl-type)`, `A15`, `bcc` | 原型字典 / AFLOW Prototype API | 中 |
| Pearson / Strukturbericht | `cF4`, `hP2` | 对照表 | 低 |
| 晶体学数据库 ID | `CCDC 1234567`, `ICSD 12345`, `COD 1000010` | 调对应数据库 API / 本地镜像 | 低中 |
| 作者代码/数据仓库 | 论文正文给 GitHub / Zenodo / figshare URL | 下载仓库 → 扫描 `.cif/.vasp/POSCAR/.xyz` | 低中（新论文越来越多）|
| 附件里的 `.xyz` / `.res` (AIRSS) | SI ZIP 内 | ASE 读取 `.xyz`；`.res` 有专用 parser | 低 |
| 纯文字描述 | "ABAB 层状堆积…"、"distorted rutile" | 标记低置信度，必要时人工 | 低（尾部长 tail）|

实现要点：
- 强制 **function calling / tool use** 输出 schema，避免 LLM 幻觉。
- 单位归一化：Å / pm / a.u.、GPa / kbar、deg / rad。
- 多候选：同一论文可能报告多压强下的多个相，schema 为 list。

### 3.6 结构重建
- **空间群 + Wyckoff**：`pymatgen.Structure.from_spacegroup(sg, lattice, species, coords)` 或 ASE `crystal()` / `spglib`.
- **原型名**：
  - 自建常见原型字典（bcc / fcc / hcp / B1 / B2 / B3 / A15 / C15 / Cmcm-type 常见高压相）。
  - 复杂情况对接 [AFLOW Prototype Encyclopedia](https://aflow.org/prototype-encyclopedia/)（REST API 可查）。
- **Pearson / Strukturbericht**：`pymatgen` + AFLOW 对照表。
- 输出：
  ```python
  structure.to(filename="out.cif")
  structure.to(filename="POSCAR", fmt="poscar")
  ```

### 3.7 验证
LLM 抽取最常见的错误：单位错、空间群写错、Wyckoff 位点与空间群不兼容、化学计量不一致。必须自动校验：

| 检查项 | 方法 |
|---|---|
| 对称性自洽 | `spglib.get_symmetry_dataset` 反查空间群是否与声明一致 |
| 化学计量 | Z × formula 单位 原子数 vs Wyckoff 合计 |
| 键长合理性 | 最近邻距离在物理合理范围（如 H–H > 0.6 Å，金属–金属 > 2 Å） |
| 压强区间一致 | 抽取的多相 pressure 区间与论文文本一致 |

**Round 2 决策**：**不做 MLIP 单点能量验证**。原因：依赖太重，收益/成本比不划算，校验留给 schema + 对称性反查 + 键长三件套，够用。

### 3.8 去重与入库
- **指纹**：`pymatgen.analysis.structure_matcher.StructureMatcher` 或 SOAP / 模拟 XRD 图谱。
- **元数据**：composition, pressure, space_group, prototype, doi, confidence, ingestion_time。
- **存储**：初期 JSONL + CIF 目录即可；规模大后迁移到 MongoDB / Postgres + 对象存储。

---

## 4. 实施阶段划分

按风险从低到高、依赖从底向上推进，每阶段都要有可 demo 的产出。

### Phase 0 · 基线与数据准备（3–5 天）
- **Round 2**：用户手头已有 ground truth 文献集合，只需整理（DOI / 结构答案 / 压强 / 体系 → 统一 CSV）。
- 目标数量：**20–30 篇**足够打通 pipeline，后续再扩。
- 建立评测指标：
  - 检索/粗筛/细筛：召回率、精度
  - 结构抽取：space group 完全匹配、晶格参数 RMS 误差 ≤ 1%、`StructureMatcher` 匹配率
- 目录结构初稿：
  ```
  servers/
    hp_literature_mcp.py       # 文献检索 + 下载 + PDF 解析
    hp_structure_build_mcp.py  # 结构构建 + 验证
  skills/
    hp-screen/                 # 粗筛 + 细筛 prompt
    hp-extract/                # schema-constrained 结构抽取
    hp-prototype-resolve/      # 原型名解析 prompt
  data/
    library/                   # 自有 PDF + SI（输入）
    papers/                    # 解析后的 structured JSON
    structures/                # 输出的 CIF / POSCAR
    ground_truth/              # 手标答案 CSV
  ```

### Phase 1 · 文献 & PDF 管道（1 周，**Round 2 重构**）
优先级调整：**自有库 → 期刊 + SI → arXiv**。
- `ingest_local_library(path)` — 扫描本地目录，建立 `{doi, pdf_path, si_paths}` 索引
- `fetch_journal_paper(doi)` — Crossref/Unpaywall/订阅渠道下载正文 PDF
- `fetch_si(doi)` — **专门模块**，抓取期刊 landing page 的 SI 区块（HTML 解析）
- `parse_pdf(path) -> structured_json` — Nougat/MinerU 主，pymupdf 兜底
- `parse_si_bundle(path) -> [structured_json | cif_text | poscar_text]` — **专门处理 SI**，先扫 `.cif`/`POSCAR`/`.res`/`.xyz` 直接提取，剩下的再走 PDF 解析
- 产出：自有库 + 20–30 篇补充下载的结构化 JSON

### Phase 2 · 粗筛 + 细筛 Skill（3–5 天）
- 编写 `hp-screen` skill：接收 JSON，输出高压相关性 + 结构预测相关性 + 置信度。
- 在 Phase 0 ground truth 上评测，目标：粗筛召回 ≥ 95%，细筛精度 ≥ 80%。

### Phase 3 · 结构信息抽取（1–2 周，核心难点，**Round 2 扩展**）
- 定义 pydantic schema（含 properties 子对象，见 3.5）。
- 编写 `hp-extract` skill，function calling 强制 schema 输出。
- **多路径抽取**（按成功率从高到低）：
  1. SI `.cif` 文件 → pymatgen 直接解析（**不走 LLM**）
  2. SI / 正文中的 POSCAR 文本块 → 正则定位 + ASE 解析（**不走 LLM**）
  3. SI 里的 `.res` (AIRSS) / `.xyz` → ASE 读取
  4. 论文表格里的 Wyckoff 表 → LLM + 表格 JSON
  5. 正文里的空间群 + 晶格 + 原型名 → LLM
  6. CCDC/ICSD/COD ID → 查对应数据库 API
  7. 论文提到的 GitHub/Zenodo/figshare URL → 下载仓库扫结构文件
- 评测：在 ground truth 上，空间群准确率 ≥ 90%，晶格参数误差 ≤ 1%。

### Phase 4 · 结构重建 + 原型库（1 周，**Round 2 决策：优先依赖 AFLOW**）
- `hp_structure_build_mcp.py`：
  - `build_from_wyckoff(sg, lattice, sites) -> Structure`
  - `build_from_prototype(prototype_name, composition, lattice_params) -> Structure` — **优先调 AFLOW Prototype API**，本地只维护一个别名规范化表（B1 ↔ NaCl-type ↔ rock-salt）
  - `load_cif(text) / load_poscar(text) -> Structure`
  - `fetch_from_db(external_id) -> Structure` — CCDC/ICSD/COD
  - `fetch_from_repo(url) -> [Structure]` — GitHub/Zenodo 仓库扫描
  - `export(structure, fmt) -> file_path`

### Phase 5 · 验证层（3–5 天，**Round 2：不做 MLIP**）
- 对称性反查（spglib）
- 化学计量校验
- 键长合理性
- 不集成 MLIP 单点（过重，收益有限）

### Phase 6 · 入库 + 去重 + Review UI（1 周）
- JSONL + CIF 目录，`structure_matcher` 去重。
- 简易 CLI / web UI，供人工 review 低置信度条目（streamlit 最快）。

### Phase 7 · 规模化 + 期刊扩展（持续）
- 扩展到 PRL / PRB / Nature 系列（走版权合规渠道）。
- 每周自动拉新 arXiv → 增量入库。
- 与 Materials Project / AFLOW / MPDS 做交叉验证。

---

## 5. 技术难点与应对

| # | 难点 | 具体表现 | 应对策略 |
|---|---|---|---|
| 1 | PDF 解析质量 | 双栏、希腊字母、化学式下标、表格合并单元格 | Nougat/MinerU 优先，pymupdf 兜底，表格 JSON 单独抽取 |
| 2 | **SI 获取**（主战场）| 期刊 SI 链接藏在 landing page HTML，格式各异（PDF/ZIP）| 期刊 landing page 解析器；先抓 `.cif/POSCAR/.res/.xyz`，再处理 PDF |
| 3 | **结构表达形式远超 5 种** | CIF / POSCAR 直贴 / Wyckoff 表 / 原型 / Pearson / CCDC ID / 仓库 URL / 文字 | 多路径抽取（见 Phase 3），优先级按成功率排 |
| 4 | LLM 幻觉 | 空间群写错、Wyckoff 编造、单位混淆 | Schema 强约束 + 自动对称性反查 + 低置信度 flag |
| 5 | 空间群 ↔ Wyckoff 一致性 | 论文常简写，如 "H at (0,0,0)" 没说 Wyckoff letter | spglib 反推 Wyckoff letter，冲突时走 LLM 再问 |
| 6 | 单位与约定 | Å/pm, GPa/kbar, fractional vs Cartesian | schema 层单位归一化，抽取时要求显式单位字段 |
| 7 | 非标空间群设置 | 单斜/正交常有 origin choice 1/2、非标准 cell | 在 schema 中要求 `hall_symbol` 或 `origin_choice` |
| 8 | 多相 / 多压强 | 一篇论文 10 个压强点 × 3 个相 | schema 用 list，结构文件命名 `{doi}_{phase}_{P}.cif` |
| 9 | 原型别名 | B1 / NaCl-type / rock-salt / Fm-3m + cF8 可能都是同一个 | 维护别名表 + AFLOW API，skill 输出规范名 |
| 10 | 版权与合规 | 期刊 PDF / sci-hub 涉合规 | 原文仅本地使用，不外传；对外库只存 metadata + 抽取后的结构；商用场景必须订阅渠道 |
| 11 | 规模 vs 成本 | 规模大（用户明示）| Haiku 粗筛 / Sonnet 抽取 / Opus 仅复核；高成功率路径（CIF/POSCAR 直解）不走 LLM |
| 12 | Ground truth | 已有集合，需要整理 | CSV 统一格式：`doi, phase_id, pressure, space_group, lattice_a/b/c/α/β/γ, cif_path` |
| 13 | **作者代码仓库的结构** | GitHub/Zenodo/figshare 链接散落正文 | 正则抓 URL + API 下载 + 递归扫 `.cif/.vasp/POSCAR` |

---

## 6. 接口草案（Round 2 修订）

### MCP Tools
```
# hp_literature_mcp
ingest_local_library(path)                           -> [paper_meta]
fetch_journal_paper(doi)                             -> {pdf_path, landing_html}
fetch_si(doi)                                        -> [si_file_path]
search_arxiv_hp(query, categories, date_range, n)    -> [paper_meta]
parse_pdf(pdf_path)                                  -> structured_json
parse_si_bundle(si_path)                             -> [cif_text | poscar_text | structured_json]
fetch_repo_structures(url)                           -> [structure_file]   # GitHub/Zenodo/figshare

# hp_structure_build_mcp
build_from_wyckoff(sg, lattice, sites, origin_choice=None) -> cif_text
build_from_prototype(prototype, composition, lattice_params) -> cif_text   # 优先 AFLOW
load_cif_text(cif_text)                              -> structure_summary
load_poscar_text(poscar_text)                        -> structure_summary
fetch_from_db(external_id)                           -> structure_summary  # CCDC/ICSD/COD
validate_structure(structure, expected_composition, expected_sg) -> report
export_structure(structure, fmt)                     -> file_path
```

### Skills
```
hp-screen              : 粗筛+细筛
hp-extract             : schema-constrained 结构抽取（含 properties 子对象）
hp-prototype-resolve   : 原型名 → AFLOW 规范名 + 别名
```

---

## 7. 开放讨论问题（Round 2 已决）

1. ~~优先 arXiv 还是期刊？~~ → **自有库 > 期刊+SI > arXiv**。
2. ~~Schema 粒度~~ → **加 `properties` 子对象（能量/动力学/Tc/Eg），作为次要字段**。
3. ~~验证强度~~ → **不做 MLIP 单点，只做对称性+化学计量+键长三件套**。
4. ~~Review UI~~ → **Web UI，规模大，必须支持批量检索和 3D 预览**。
5. ~~ground truth 来源~~ → **用户自有，整理即可**。
6. ~~原型库~~ → **优先依赖 AFLOW API，本地只维护别名规范化表**。

新增：
7. **结构表达形式扩展**：除 CIF/Wyckoff/原型/Pearson/文字 五种之外，至少还要覆盖 **POSCAR 直贴 / `.res` (AIRSS) / `.xyz` / CCDC-ICSD-COD ID / GitHub-Zenodo-figshare 仓库**。
8. **合规**：期刊 PDF 与 sci-hub 内容仅本地使用，不入公开库；商用需走订阅渠道。

---

## 8. MVP 目标（Round 2 更新）

**两周内**能做到：
- 输入：本地一批文献 PDF + SI（已有自有库）
- 输出：若干 CIF 文件 + 一张 CSV（compound, pressure, space_group, prototype, doi, confidence）
- 覆盖：SI 中含完整 CIF / POSCAR 的论文（最易情形，不走 LLM 建结构，只走 LLM 判相关性）
- 评测：在用户已有 ground truth 的 10 篇论文上，空间群准确率 ≥ 90%，StructureMatcher 匹配率 ≥ 80%

以 MVP 为锚点，后续逐步扩展到 Wyckoff 表、原型名、外部 DB ID、仓库 URL。

---

## 9. 讨论记录

### 2026-05-09 · 首次讨论
- 确定整体 pipeline：检索 → 解析 → 粗筛 → 细筛 → 抽取 → 重建 → 验证 → 入库。
- 确定技术栈：arxiv API + Nougat/MinerU + Claude (Haiku/Sonnet) + pymatgen/spglib + AFLOW Prototype。
- 组件形态：MCP server 负责有状态工具，Skill 负责固定 prompt。
- 核心难点排序：PDF 解析 > 结构信息抽取 > SI 获取 > 验证。
- MVP 路线：先搞定 arXiv + SI 中附带 CIF 的论文，再扩展 Wyckoff 与原型名。

### 2026-05-09 · Round 2 · 用户反馈后的修订
用户决策：
1. **数据源优先级调整**：自有文献库 / 期刊 + SI > arXiv。理由：arXiv 没有附件系统，结构多在期刊 SI。
2. **Schema**：性质类（能量 / 动力学 / Tc / 带隙）纳入，作为 `properties` 子对象，但不是主抽取目标。
3. **不做 MLIP 单点**：收益 / 成本不划算。
4. **Ground truth**：用户手头已有，只需整理为统一 CSV。
5. **原型库**：优先依赖 AFLOW API，本地只做别名规范化。
6. **结构表达形式扩展**：不止 CIF/Wyckoff/原型/Pearson/文字，还包括 **POSCAR 直贴、`.res`、`.xyz`、CCDC/ICSD/COD ID、GitHub/Zenodo/figshare 仓库链接**。
7. **规模会很大**：Web UI 必需，成本控制要做。

Round 2 架构影响：
- Phase 1 重构：加入 `ingest_local_library` / `fetch_journal_paper` / `fetch_si` / `parse_si_bundle` / `fetch_repo_structures`。
- Phase 3 多路径抽取：SI 里的 `.cif/.vasp/POSCAR/.res/.xyz` 走非 LLM 解析（最高成功率），LLM 只在必要时介入。
- Phase 4 简化：原型库不再自建，调 AFLOW。
- Phase 5 简化：不做 MLIP。
- Phase 6 强化：必须 Web UI，考虑 PostgreSQL + 对象存储。

### 2026-05-15 · Round 3 · 进一步收敛 + 启动 MVP
用户决策：
1. **期刊 SI 解析**：先不管多期刊适配器问题，MVP 阶段只处理已下载到本地的 SI 文件。
2. **sci-hub**：外置。代码只消费已下载的 PDF，不内置 sci-hub 调用逻辑。用户自行下载放入 `data/library/`。
3. **GitHub/Zenodo/figshare**：MVP 不包含。只在 schema 中记录 URL 字段，后续视情况扩展。
4. **Properties 抽取粒度**：论文级别标签即可（如"该论文报告了 Tc = 250K"），不需要绑定到具体相+压强组合。
5. **规模**：前期几篇试试跑通 pipeline，后面扩展到千~万篇。数据库选型按万篇规划。
6. **行动**：立即启动 MVP，拿 10 篇跑通闭环。

Round 3 架构影响：
- Phase 1 进一步简化：`fetch_si` / `fetch_journal_paper` 暂不实现，只做 `ingest_local_library` + `parse_si_bundle`。
- Phase 3 `external_repo_url` 字段保留但不实现抓取逻辑。
- Properties 抽取降为论文级标签，不做相级绑定。
- MVP 范围明确：10 篇本地文献 → SI 中 CIF/POSCAR 直解 → CSV + CIF 输出。
