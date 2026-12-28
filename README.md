# skill-diet

[![CI](https://github.com/siuserxiaowei/skill-diet/actions/workflows/ci.yml/badge.svg)](https://github.com/siuserxiaowei/skill-diet/actions/workflows/ci.yml)
![Python 3.10+ (3.9 compat)](https://img.shields.io/badge/python-3.10%2B%20%283.9%20compat%29-blue)
![Zero Dependencies](https://img.shields.io/badge/dependencies-0%20%28stdlib%20only%29-brightgreen)
![License: MIT](https://img.shields.io/badge/license-MIT-green)

> **给强模型时代的 Agent Skill 做断舍离、零 Token 休眠、SSOT 单真源统一与瘦身升级。**  
> 零第三方依赖（Python 3.10+ CI 持续验证，兼容 3.9+ 标准库），覆盖 12 个主流 Agent 客户端全局 Skill 目录，完整跑通 **「只读体检 → 可逆清理/休眠/SSOT → 强模型重构 → 自动验收集成」**。

[English README](./README_EN.md)

---

## 为什么需要 `skill-diet`？

大模型迭代很快，很多开发者电脑里却堆着半年前装的几百个 Skill：
- **开局先烧一大截上下文**：上百条冗长 `description` 每次新会话固定注入系统提示词，触发冲突和隐性阴影覆盖（Shadowing）频发。
- **弱模型保姆 Prompt 正在拖累强模型**：为旧模型写的 200~400 行基础教学和死板 `"NEVER / 严禁"` 列表，在现代强模型下不仅没增益，还会拉低推理和审美上限。
- **多端碎片化与配置漂移**：同时用 Claude Code、Codex、Antigravity、Cursor、Windsurf、OpenClaw 等客户端，到处复制实体目录、残留断链和 `skills.json` / `config.toml` 死条目。

`skill-diet` 不只查“谁 30 天没用过”，而是结合 **弱模型坏味道评分（0–100）**、**中英文双语语义重叠检测**、**遥测盲区保护**、**零 Token 休眠** 和 **全可逆隔离/回滚**，把 Skill 库一次性治到位。

---

## 核心能力（v0.2.0）

1. **双轴四象限 + 遥测盲区保护（`Clean` / `Dedupe` / `Upgrade` / `Keep`）**
   - 自动扫描 30 天本地会话日志（支持 Claude Code、Codex `.jsonl` 与 `.jsonl.zst`、Antigravity），精确区分工具调用与自然语言提及。
   - **遥测诚实声明**：Cursor、OpenClaw、Windsurf、Roo、OpenCode、Cline 等暂无本地会话日志解析器，这些目录的 Skill 会被标记 `usage_known: false`，**绝不会**仅因 0 调用被误判为可删僵尸。
2. **12 大全局目录发现 + 客户端启动预算 & Shadowing 预警**
   - 自动探测 `~/.agents/skills`、`~/.claude/skills`（支持 `$CLAUDE_CONFIG_DIR`）、`~/.codex/skills`（支持 `$CODEX_HOME`）、`~/.gemini/skills`、`~/.gemini/config/skills`、`~/.gemini/antigravity-cli/skills`、`~/.cursor/skills`、`~/.openclaw/skills`、`~/.codeium/windsurf/skills`、`~/.roo/skills`、`~/.config/opencode/skills`、`~/.cline/skills`（或任意自定义 `--root`）。
   - 输出各客户端可见 `description` 字符数、估算启动 Token 以及同名跨目录覆盖（Shadowing）告警。
3. **弱模型坏味道评分（`skill_smell.py`）+ 双语语义重叠检测**
   - 0–100 加性健康分（`health_score`），内置 7 类中英双语弱模型坏味道检测（自动屏蔽代码块，豁免真实安全门禁）。
   - 零依赖中英文 TF-IDF 余弦 + IDF-Jaccard 重叠引擎，识别互相抢触发词的重复 Skill（自动抑制同套件子技能误报）。
4. **全可逆操作 + 零 Token 休眠（`hibernate`）+ SSOT 分歧保护**
   - 所有变更命令支持 `--dry-run` 预览；隔离区自动生成 `MANIFEST.json`、跨平台 `restore.py` 和防注入 `restore.sh`（支持一键回滚普通清理与 SSOT 合并）。
   - 对低频但不想删除的季节性 Skill，用 `hibernate` 设为手动触发（写入 `disable-model-invocation: true` 与 `agents/openai.yaml`），平时 0 启动 Token，需要时 `/skill-name` 仍可随时唤醒。
   - `ssot` 自动比对内容哈希，发现多端副本内容已分歧时默认拒绝覆盖，需人工 diff 后显式 `--force-diverged`。
5. **强模型重构指南 + 轻量原子备份 + 自动化验收**
   - `upgrade-plan` 给出逐章节下沉 `references/` 建议；`backup` 原子拷贝并自动跳过 `.venv` / `node_modules` / `.git` / `temp_*` 目录。
   - `check --run-tests` 自动校验 0 断链、Frontmatter、相对路径引用、Python/Shell 静态语法（`py_compile` / `bash -n`），并在清洗环境变量 + 超时保护下运行 `unittest` / `npm test`。
   - `compare` 生成前后战绩卡，支持 `--anonymize`（匿名化技能名）和 `--share-card`（一键分享单行摘要）。

---

## 效果一览（全合成示例）

### 1. 60 秒只读体检输出

```text
# skill-diet Audit Report (Read-Only)
- Roots scanned: **4** | Unique skills: **38** | Physical copies: **51** (duplicates: **11**)
- Broken symlinks: **3** | Stray root entries: **2**
- Visible `description` chars: **8,420** (~2,105 est. tokens) | Total `SKILL.md` lines: **3,140** | Avg health: **74.2/100**
- Telemetry coverage: claude (124 files), codex (48 files), antigravity (19 files) | Uncovered roots: cursor
- 4-Quadrant triage: **Clean 10** · **Dedupe 11** · **Upgrade 5** · **Keep 12**
```

### 2. 核心理念示例：Context, Not Control（重构前后对比）

```diff
--- a/example-cli-wrapper/SKILL.md  (186 lines, 340-char description, health 48/100)
+++ b/example-cli-wrapper/SKILL.md  (38 lines, 128-char description, health 96/100)
@@ -1,4 +1,4 @@
 ---
 name: example-cli-wrapper
-description: Use this comprehensive skill whenever you need to run example-cli, format outputs, debug JSON errors, remember bash quoting rules, or follow 12 mandatory steps. Always read everything carefully.
+description: Run example-cli queries safely, handle non-obvious pagination flags, and verify output schemas. Use for example-cli tasks only.
 ---
-## Basic Bash & JSON Rules (110 lines removed — frontier models already know this)
-## NEVER do X / ALWAYS do Y (38 lines removed — rigid bans hurt edge-case judgment)
+## Commands & Non-Obvious Traps (kept — irreplaceable local signal)
+- Requires `--json --cursor` for >100 rows; default table output truncates silently.
+- Reads token from `EXAMPLE_CLI_TOKEN`; never echo secrets into logs.
+- Full schema examples: [references/schemas.md](references/schemas.md)
```

### 3. SSOT 单真源收敛前后

```text
BEFORE（3 份各自漂移的实体副本）:
  ~/.agents/skills/my-cli-tool/     (v2，昨天更新)
  ~/.claude/skills/my-cli-tool/     (v1，陈旧副本)
  ~/.codex/skills/my-cli-tool/      (v1，陈旧副本)

AFTER（1 份单真源 + 软链）:
  ~/.agents/skills/my-cli-tool/     (Single Source of Truth)
  ~/.claude/skills/my-cli-tool  -> ~/.agents/skills/my-cli-tool
  ~/.codex/skills/my-cli-tool   -> ~/.agents/skills/my-cli-tool
```

---

## 快速安装

仅需 **Python 3.10+**（零第三方 pip 包，代码兼容 Python 3.9+）。如使用 `npx skills` 则需 Node.js 18+；也可纯 `git clone` 无 Node 运行。

### 方式一：`npx skills` 一键全局安装（推荐）

```bash
npx skills add siuserxiaowei/skill-diet -g
```

### 方式二：手动 `git clone`（无 Node 依赖）

```bash
git clone https://github.com/siuserxiaowei/skill-diet ~/.agents/skills/skill-diet
ln -s ~/.agents/skills/skill-diet ~/.claude/skills/skill-diet
ln -s ~/.agents/skills/skill-diet ~/.codex/skills/skill-diet
```

> **平时 0 Token 触发方式**：本仓库自带 `disable-model-invocation: true`（Claude Code 等客户端生效）与 `agents/openai.yaml` 的 `allow_implicit_invocation: false`（Codex 生效）。在会话中显式输入 `/skill-diet`（Codex 亦可用 `$skill-diet`）或直接运行下方 CLI。

---

## 统一 CLI 用法（`scripts/skill_diet.py`）

> 底层脚本 `skill_audit.py` / `skill_smell.py` / `skill_clean.py` / `skill_verify.py` 同样可直接独立运行。Windows 用户请将下方示例中的 `python3` 替换为 `python`（或 `py -3`）。

```bash
DIET="$HOME/.agents/skills/skill-diet/scripts/skill_diet.py"
ARCHIVE="$HOME/.skill-diet-archive/$(date +%Y%m%d)"
```

### 1. 只读体检与单技能健康评分（不改任何文件）

```bash
# 全量多端审计（JSON 报告自动设为 0600 权限）
python3 "$DIET" scan --days 30 --json "$ARCHIVE/scan-before.json"

# 单独评估某个 Skill 的弱模型坏味道得分
python3 "$DIET" smell "$HOME/.agents/skills/my-core-skill"
```

### 2. 可逆清理、零 Token 休眠、SSOT 统一与死配置清理

```bash
# 先 --dry-run 预览，再去掉 --dry-run 执行可逆隔离（自动生成 restore.py 与 restore.sh）
python3 "$DIET" clean --archive-dir "$ARCHIVE" --from-scan "$ARCHIVE/scan-before.json" \
  --broken --stray --names legacy-copywriter old-demo --dry-run

# 低频但保留的 Skill：零 Token 休眠（保留文件，仅关闭隐式自动加载）
python3 "$DIET" hibernate --archive-dir "$ARCHIVE" --skill-dir "$HOME/.agents/skills/seasonal-runbook"

# 多端实体副本收敛为 ~/.agents/skills 单真源软链（移动前先探测软链权限，内容分歧默认拒绝）
python3 "$DIET" ssot --ssot-root "$HOME/.agents/skills" --archive-dir "$ARCHIVE" --names my-cli-tool

# 清理 skills.json / config.toml 中的死条目（支持显式 --claude-settings，绝不误动未指定配置）
python3 "$DIET" prune-configs --archive-dir "$ARCHIVE"

# 随时回滚单个、按桶或全部（Windows / macOS / Linux 通用）
python3 "$ARCHIVE/restore.py" --list
python3 "$ARCHIVE/restore.py" --name legacy-copywriter
python3 "$ARCHIVE/restore.py" --all
# macOS / Linux 亦可直接运行："$ARCHIVE/restore.sh" all

# 确认无误后彻底释放隔离区空间（要求 MANIFEST.json 哨兵与 --yes；保留 pre-upgrade-backups 和顶层 .md/.txt）
python3 "$DIET" purge --archive-dir "$ARCHIVE" --yes
```

### 3. 核心 Skill 升级规划、原子备份、验收与战绩对比

```bash
# 查看逐章节下沉 references/ 建议
python3 "$DIET" upgrade-plan --skill-dir "$HOME/.agents/skills/my-core-skill"

# 升级前轻量原子备份（自动跳过 .venv / node_modules / .git / temp_*，绝不覆盖已有快照）
python3 "$DIET" backup --backup-root "$ARCHIVE/pre-upgrade-backups" --skill-dir "$HOME/.agents/skills/my-core-skill"

# 升级后全量检查（建议传 --root 保持范围明确；校验 0 断链 + Frontmatter + 相对路径 + 语法 + 隔离单测）
python3 "$DIET" check --root "$HOME/.agents/skills" --run-tests --timeout 60 --upgraded "$HOME/.agents/skills/my-core-skill"

# 重扫并输出前后对比战绩卡（支持 --anonymize 匿名与 --share-card 分享块）
python3 "$DIET" scan --days 30 --json "$ARCHIVE/scan-after.json"
python3 "$DIET" compare --before "$ARCHIVE/scan-before.json" --after "$ARCHIVE/scan-after.json" \
  --out "$ARCHIVE/scorecard.md" --anonymize --share-card
```

---

## 战绩卡示例（全合成示例，与 `compare` 输出格式一致）

| Metric | Before | After | Change |
|---|---:|---:|---:|
| Unique Skills | 140 | **62** | **-55.7%** |
| Physical Skill Copies | 218 | **62** | **-71.6%** |
| Duplicate Skill Names | 46 | **0** | **-100.0%** |
| Broken Symlinks | 9 | **0** | **-100.0%** |
| Stray Root Entries | 4 | **0** | **-100.0%** |
| Visible Description Chars | 24,800 | **8,120** | **-67.3%** |
| Est. Visible Startup Tokens | 6,200 | **2,030** | **-67.3%** |
| Total SKILL.md Lines | 11,420 | **3,180** | **-72.2%** |
| Avg Health Score (0-100) | 61.4 | **91.8** | **+49.5%** |

- Quadrant shifts: Clean `58 → 0` · Dedupe `32 → 0` · Upgrade `8 → 0` · Keep `42 → 62`

---

## 深度参考文档

- [强模型重构指南（12 类弱模型坏味道与反例）](./references/upgrade-playbook.md)
- [受控匹配 A/B 验收协议](./references/ab-bare-test.md)
- [12 大客户端目录优先级、遥测覆盖矩阵与常见陷阱](./references/multi-agent-roots.md)

---

## 跨平台与安全边界

- **跨平台支持**：核心审计、休眠、备份、验收与 `restore.py` 原生支持 macOS、Linux 与 Windows（CI 在 Linux Python 3.10–3.13 + macOS + Windows 持续验证，代码兼容 Python 3.9+；`tomllib` TOML 校验在 Python 3.11+ 自动启用）。Windows 下执行 `ssot` 创建软链需开启 Developer Mode 或管理员权限（无权限时会在移动文件前安全预检并拒绝）。
- **最小权限与隐私保护**：隔离区目录权限为 `0700`，扫描 JSON 与清单文件为 `0600`，报告内自动脱敏常见 API Key/Token；建议不要公开分享原始 `scan-*.json`，对外分享请使用 `compare --anonymize --share-card`。
- **绝对禁区**：绝不修改 `~/.claude.json`、`.env`、凭据文件、插件目录或项目级 Skill（除非通过 `--root` 显式传入）；拒绝隔离自身（`skill-diet`）；跳过 `codex-primary-runtime` 与 `.system` 运行时目录。
- **`--run-tests` 说明**：仅对你信任的 Skill 运行 `check --run-tests`；执行过程会清洗敏感环境变量并施加重载超时保护。

## 运行测试

```bash
python3 -m unittest discover -s tests -p 'test_*.py' -v
```

## License

[MIT](./LICENSE)
