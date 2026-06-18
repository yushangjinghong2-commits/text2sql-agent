# Text2SQL Agent

这是一个面向 Spider Text-to-SQL 任务的 Agent 框架。项目支持：

- SQLite 数据库 schema 读取
- schema graph / join path 构建
- schema/value 检索
- LLM 路由：direct 或 pipeline
- pipeline 内的分解、规划、SQL 生成
- SQL 执行验证与修复
- Spider dev 批量评测
- Streamlit 可视化 Demo

## 1. 项目结构

```text
text2sql-agent/
  app.py                         # Streamlit Demo 入口
  sample.sqlite                  # 小型示例数据库
  pyproject.toml
  README.md
  src/text2sql_agent/
    agent.py                     # Agent 主流程
    db_interface.py              # SQLite 读取与执行
    retriever.py                 # schema/value 检索
    router.py                    # direct / pipeline 路由
    decomposer.py                # 问题分解
    planner.py                   # SQL 规划
    sql_generator.py             # SQL 生成
    repairer.py                  # SQL 修复
    spider_eval_runner.py        # Spider 批量评测
    direct_only_eval_runner.py   # Direct-only baseline
```

## 2. 环境安装

在项目目录下执行：

```powershell
cd C:\Users\12240\Desktop\databasePJ\text2sql-agent
python -m pip install -e ".[ui]"
```

如果 `streamlit` 命令无法识别，可以单独安装：

```powershell
python -m pip install streamlit
```

## 3. 配置模型 API

本项目使用 OpenAI-compatible Chat Completions 接口。

PowerShell 设置方式：

```powershell
$env:TEXT2SQL_USE_LLM="1"
$env:OPENAI_API_KEY="你的 API Key"
$env:TEXT2SQL_OPENAI_BASE_URL="你的 Base URL"
$env:TEXT2SQL_LLM_MODEL="你的模型名"
```

DeepSeek 示例：

```powershell
$env:TEXT2SQL_USE_LLM="1"
$env:OPENAI_API_KEY="你的 DeepSeek API Key"
$env:TEXT2SQL_OPENAI_BASE_URL="https://api.deepseek.com"
$env:TEXT2SQL_LLM_MODEL="deepseek-v4-pro"
```

这些环境变量只在当前 PowerShell 窗口有效。关闭终端后需要重新设置。

## 4. 启动 Demo

```powershell
cd C:\Users\12240\Desktop\databasePJ\text2sql-agent
streamlit run app.py
```

启动后浏览器打开：

```text
http://localhost:8501
```

## 5. Demo 界面说明

Demo 是一个左侧数据库导航 + 右侧主工作区的布局。

### 5.1 左侧 Sidebar

包含：

- SQLite database：选择要查询的数据库
- Database path：当前数据库路径
- Use LLM modules：是否启用 LLM 模块
- Schema 摘要：表数量、总行数、外键数量
- History：历史查询记录

如果本地存在 Spider 数据库，默认会选择：

```text
Spider / baseball_1
```

这是一个较大的 demo 数据库，约 26 张表、55 万行数据，更适合展示检索和多表推理能力。

### 5.2 Database Browser

左侧显示：

- 当前数据库表数量
- 总行数
- 外键数量
- 每张表的行数和列数
- 主键 / 外键信息

右侧显示：

- 当前选中表的真实数据预览
- Column Metadata
- Raw Column JSON

注意：表内容默认只显示前 30 行，避免大表一次性加载导致页面卡顿。

### 5.3 Control Panel

右侧操作面板包含：

- Final Answer：展示最终答案和 SQL
- Example question：示例问题
- Question：自然语言问题输入框
- Run Query：运行 Agent
- Clear History：清空历史

点击 `Example question` 后，`Question` 会自动变成对应示例问题。

### 5.4 Run Output

左侧下方展示完整运行过程：

- route decision
- generated SQL
- execution result
- retrieval hits
- decomposition
- plan
- ReAct trace
- raw payload

如果只想看最终结果，看右侧 `Final Answer` 即可；如果要分析 Agent 每一步，看左侧 `Run Output`。

## 6. 推荐 Demo 问题

默认 `baseball_1` 数据库下提供 2 个简单问题和 2 个复杂问题：

简单问题：

```text
How many players are in the player table?
List the top 10 teams by wins in 2010.
```

复杂问题：

```text
Which players were inducted into the Hall of Fame and also had more than 500 career home runs?
For each league in 2010, which team had the highest winning percentage?
```

复杂问题更能展示：

- 多表 join
- 聚合
- 分组
- 排序
- 子查询或窗口函数

## 7. 命令行单条查询

不使用 UI 时，也可以直接运行 CLI：

```powershell
python -m text2sql_agent.cli `
  --db "path\to\db.sqlite" `
  --question "List all students" `
  --use-llm
```

## 8. Spider 批量评测

完整 Agent 评测：

```powershell
python -m text2sql_agent.spider_eval_runner `
  --dataset "C:\Users\12240\Desktop\databasePJ\spider\spider\database\spider_data\dev.json" `
  --database-root "C:\Users\12240\Desktop\databasePJ\spider\spider\database\spider_data\database" `
  --output-dir "C:\Users\12240\Desktop\databasePJ\text2sql-agent\runs\dev_llm_200" `
  --spider-eval "C:\Users\12240\Desktop\databasePJ\spider\spider\evaluation.py" `
  --tables "C:\Users\12240\Desktop\databasePJ\spider\spider\database\spider_data\tables.json" `
  --etype all `
  --use-llm `
  --limit 200
```

Direct-only baseline：

```powershell
python -m text2sql_agent.direct_only_eval_runner `
  --dataset "C:\Users\12240\Desktop\databasePJ\spider\spider\database\spider_data\dev.json" `
  --database-root "C:\Users\12240\Desktop\databasePJ\spider\spider\database\spider_data\database" `
  --output-dir "C:\Users\12240\Desktop\databasePJ\text2sql-agent\runs\dev_direct_only_200" `
  --spider-eval "C:\Users\12240\Desktop\databasePJ\spider\spider\evaluation.py" `
  --tables "C:\Users\12240\Desktop\databasePJ\spider\spider\database\spider_data\tables.json" `
  --etype all `
  --use-llm `
  --limit 200
```

## 9. 结果文件

批量评测会在 `--output-dir` 中生成：

```text
predictions.txt          # 预测 SQL
gold.txt                 # gold SQL
records.json             # 每条样本的完整中间过程
summary.json             # 运行摘要
evaluation_stdout.txt    # Spider evaluation 输出
```

UI 每次运行也会保留：

- routing
- retrieval context
- decomposition
- plan
- SQL candidate
- execution result
- repair history

这些内容可以在 `Run Output -> Raw Payload` 中下载 JSON trace。
