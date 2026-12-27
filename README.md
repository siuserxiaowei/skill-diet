# skill-diet

> **给强模型时代的 Agent Skill 做断舍离与瘦身升级。**  
> 一次扫清 Claude Code / Codex / Antigravity / Cursor / OpenClaw 里的吃灰 Skill、断链与多端重复副本，把真正有用的核心 Skill 按 **Context, Not Control** 范式升级重构。

[English README](./README_EN.md)

---

## 为什么需要 `skill-diet`？

大模型迭代很快，很多人电脑里却还堆着半年前装的几百个 Skill：
- **开局先烧一截额度**：每开一个新会话，上百条冗长 `description` 固定塞进上下文。
- **旧 Skill 正在限制强模型发挥**：很多为弱模型写的 300+ 行保姆 Prompt（基础语法教学、互相冲突的死禁令），在现在的强模型下不仅没增益，反而拉低审美和推理上限。
- **多端碎片化与配置腐烂**：Claude Code、Codex、Antigravity、Cursor、OpenClaw 各自复制一份实体目录，改完 A 端 B 端还是旧版，外加一堆断链和死配置。

`skill-diet` 不只查“谁没用过”，而是走完 **「体检 → 安全清理 & SSOT 统一 → 强模型升级重构 → 自动跑测验收」** 全闭环。

---

## 核心亮点

1. **双轴四象限评估（调用频率 × 不可替代性）**
   - 区分“封装了真实脚本/CLI/私有数据的硬资产”与“纯 Prompt 教常识的软泡沫”；
   - 自动分成四类：**直接清理（Clean）** / **多端去重（Dedupe）** / **强模型升级（Upgrade）** / **原样保留（Keep）**。
2. **一网打尽 7 大目录 + SSOT 单真源治理**
   - 自动探测 `~/.agents/skills`、`~/.claude/skills`、`~/.codex/skills`（含 `CODEX_HOME`）、`~/.gemini/skills`、`~/.gemini/config/skills`、`~/.cursor/skills`、`~/.openclaw/skills`（也支持 `--root` 自定义）；
   - 把跨端重复实体收敛为 `~/.agents/skills/<name>` 唯一真源 + 各端软链，并顺手清掉 `skills.json` / `config.toml` 里的死条目。
3. **强模型范式升级 + 防改坏安全网**
   - 遵循 **Context, Not Control**：把 200~400 行旧 `SKILL.md` 压到 **30~60 行**，长案例下沉 `references/`，frontmatter `description` 压到 ≤160 字；
   - 升级前自动轻量备份（**默认排除 `.venv` / `node_modules` / `.git` / `temp_*`**，不拷出几百 MB 垃圾）；
   - 升级后自动校验 0 断链、Frontmatter、相对路径引用，并自动运行 Skill 自带的 `unittest` / `npm test`。
4. **平时 0 Token 占用 + 全可逆 + 战绩对比表**
   - 自带 `disable-model-invocation: true` 与 `allow_implicit_invocation: false`，平时不占上下文，手动点名才加载；
   - 默认先移入隔离区并生成 `MANIFEST.json` 和一键 `restore.sh`，显式 `--yes` 才永久清理；
   - 跑完自动输出一份前后对比战绩卡（支持直接分享）。

---

## 快速安装

零第三方依赖，仅需 **Python 3.9+** 标准库。

### 方式一：`npx skills` 一键全局安装（推荐）

```bash
npx skills add siuserxiaowei/skill-diet -g
```

### 方式二：手动 `git clone`

```bash
# 放进通用单真源目录
git clone https://github.com/siuserxiaowei/skill-diet ~/.agents/skills/skill-diet

# 按需软链到你的客户端（以 Claude Code / Codex 为例）
ln -s ~/.agents/skills/skill-diet ~/.claude/skills/skill-diet
ln -s ~/.agents/skills/skill-diet ~/.codex/skills/skill-diet
```

安装后在新会话手动输入 `/skill-diet` 即可触发。

---

## 三档命令行用法（也可直接脚本运行）

### 1. 只读体检（不改任何文件）

```bash
python3 ~/.agents/skills/skill-diet/scripts/skill_audit.py \
  --days 30 \
  --json /tmp/skill-diet-before.json
```

### 2. 可逆清理、SSOT 去重与死配置清理

```bash
# 隔离确认要清的断链、杂文件和僵尸 Skill（自动生成 restore.sh）
python3 ~/.agents/skills/skill-diet/scripts/skill_clean.py quarantine \
  --archive-dir ~/.skill-diet-archive/20261227 \
  --from-scan /tmp/skill-diet-before.json \
  --broken --stray \
  --names legacy-copywriter old-demo-skill

# 将多端重复实体统一收敛为 ~/.agents/skills 单真源软链
python3 ~/.agents/skills/skill-diet/scripts/skill_clean.py ssot \
  --ssot-root ~/.agents/skills \
  --archive-dir ~/.skill-diet-archive/20261227 \
  --names my-cli-tool

# 清理 skills.json / config.toml 中的死条目（自动备份原配置）
python3 ~/.agents/skills/skill-diet/scripts/skill_clean.py prune-configs \
  --archive-dir ~/.skill-diet-archive/20261227

# 后悔了？随时一键恢复单个或全部
~/.skill-diet-archive/20261227/restore.sh legacy-copywriter
~/.skill-diet-archive/20261227/restore.sh all

# 确认无误后彻底释放归档空间（会保留 pre-upgrade-backups）
python3 ~/.agents/skills/skill-diet/scripts/skill_clean.py purge \
  --archive-dir ~/.skill-diet-archive/20261227 --yes
```

### 3. 核心 Skill 升级前备份、自动验收与战绩对比

```bash
# 升级前轻量备份（自动跳过 .venv / node_modules / .git）
python3 ~/.agents/skills/skill-diet/scripts/skill_verify.py backup \
  --backup-root ~/.skill-diet-archive/20261227/pre-upgrade-backups \
  --skill-dir ~/.agents/skills/my-core-skill

# 升级后全量校验 + 自动跑单测
python3 ~/.agents/skills/skill-diet/scripts/skill_verify.py check \
  --run-tests \
  --upgraded ~/.agents/skills/my-core-skill

# 重扫并生成前后对比战绩卡
python3 ~/.agents/skills/skill-diet/scripts/skill_audit.py --days 30 --json /tmp/skill-diet-after.json
python3 ~/.agents/skills/skill-diet/scripts/skill_verify.py compare \
  --before /tmp/skill-diet-before.json \
  --after /tmp/skill-diet-after.json
```

---

## 效果示例（典型多端重度用户）

| Metric | Before | After | Change |
|---|---:|---:|---:|
| Unique Skills | 300+ | **75** | **-75.0%** |
| Physical Skill Copies | 520+ | **75** | **-85.6%** |
| Broken Symlinks | 15 | **0** | **-100.0%** |
| Visible Description Chars | 38,000+ | **12,600** | **-66.8%** |
| Upgraded Core `SKILL.md` Lines | 1,700+ | **340** | **-80.0%** |

---

## 安全边界

- 绝不触碰 `~/.claude.json`、环境变量密钥、凭据文件、插件目录或项目级 Skill（除非用户显式 `--root` 指定）。
- 绝不在报告中打印凭据或私人规则正文。
- 拒绝隔离自身（`skill-diet`）。

## 运行测试

```bash
python3 -m unittest discover -s tests -p 'test_*.py' -v
```

## License

[MIT](./LICENSE)
