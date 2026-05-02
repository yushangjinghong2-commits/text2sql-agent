# 当前 Text-to-SQL 框架问题分析

## 1. 当前目标

当前系统的目标是：针对 Spider 风格的 Text-to-SQL 任务，用一个模块化智能体框架替代单次端到端 Prompt。

系统希望完成的事情是：

1. 输入一条自然语言问题。
2. 读取当前数据库的 schema。
3. 将问题和表、列、值、连接路径对齐。
4. 生成结构化中间计划。
5. 生成可执行的 SQLite SQL。
6. 用 Spider 官方评测方式进行评测。

本文档主要说明：

1. 原始问题是什么。
2. 当前每一步的输入与输出是什么。
3. 当前框架主要卡在哪些地方。

## 2. 原始问题是什么

系统当前要解决的问题，类似下面这条 Spider 样本：

```text
What is the average, minimum, and maximum age of all singers from France?
```

这条样本的标准答案（gold SQL）应该是：

```sql
SELECT avg(age), min(age), max(age)
FROM singer
WHERE country = 'France'
```

为了方便后续分析，这里把它明确记为：

### 示例问题

```text
What is the average, minimum, and maximum age of all singers from France?
```

### 标准答案

```sql
SELECT avg(age), min(age), max(age)
FROM singer
WHERE country = 'France'
```

### 这道题真正要求系统做的事情

1. 主表应是 `singer`
2. 过滤条件应是 `country = 'France'`
3. 聚合目标列应是 `age`
4. 聚合函数不是 `count`，而是同时输出 `avg / min / max`
5. 不需要 join
6. 不需要子查询

这意味着系统必须正确完成以下任务：

1. 识别这是一个聚合问题。
2. 识别这里需要三个聚合：`avg`、`min`、`max`。
3. 识别相关表是 `singer`。
4. 识别 `France` 应该对应 `singer.Country`。
5. 识别要聚合的数值列是 `singer.Age`。
6. 避免把这个问题错误塌缩成一个泛化的 `COUNT(*)` 模板。

## 3. 当前整体流程

当前主链路是：

```text
question
-> retriever
-> decomposer
-> planner
-> sql_generator
-> validate_sql
-> execute_sql
-> repairer（仅执行失败时触发）
```

相关核心文件：

1. [agent.py](C:/Users/12240/Desktop/databasePJ/text2sql-agent/src/text2sql_agent/agent.py:1)
2. [retriever.py](C:/Users/12240/Desktop/databasePJ/text2sql-agent/src/text2sql_agent/retriever.py:1)
3. [decomposer.py](C:/Users/12240/Desktop/databasePJ/text2sql-agent/src/text2sql_agent/decomposer.py:1)
4. [planner.py](C:/Users/12240/Desktop/databasePJ/text2sql-agent/src/text2sql_agent/planner.py:1)
5. [sql_generator.py](C:/Users/12240/Desktop/databasePJ/text2sql-agent/src/text2sql_agent/sql_generator.py:1)
6. [verifier.py](C:/Users/12240/Desktop/databasePJ/text2sql-agent/src/text2sql_agent/verifier.py:1)
7. [repairer.py](C:/Users/12240/Desktop/databasePJ/text2sql-agent/src/text2sql_agent/repairer.py:1)

## 3. 一个完整示例：从问题到标准答案

下面用同一个例子贯穿全文：

### 原始自然语言问题

```text
What is the average, minimum, and maximum age of all singers from France?
```

### 对应标准 SQL

```sql
SELECT avg(age), min(age), max(age)
FROM singer
WHERE country = 'France'
```

### 如果中间表示正确，理想上应该长这样

```json
{
  "candidate_tables": ["singer"],
  "candidate_columns": ["singer.Age", "singer.Country"],
  "filters": ["France"],
  "grounded_filters": [
    {"table": "singer", "column": "Country", "value": "France"}
  ],
  "requires_aggregation": true,
  "requires_ordering": false,
  "requires_nested": false
}
```

对应的更强 `plan` 应该至少表达：

```json
{
  "selected_tables": ["singer"],
  "selected_columns": ["singer.Age", "singer.Country"],
  "aggregation": "avg_min_max",
  "group_by": [],
  "having": [],
  "order_by": null,
  "limit_value": null,
  "nested_strategy": null,
  "set_operation": null,
  "subquery_goal": null
}
```

注意：

这里我特意写成 `avg_min_max`，是为了说明当前系统真正缺的是什么。

当前框架里 `aggregation` 往往只有：

- `auto`
- `count`
- `sum`
- `avg`
- `min`
- `max`

但像这道题这种“多聚合组合”，其实应该有更具体的结构标签，否则 generator 很容易塌成 `COUNT(*)`。

## 4. 整个系统的输入

### 4.1 Spider 样本输入

对 Spider 而言，一条样本通常至少包含：

```json
{
  "db_id": "concert_singer",
  "question": "What is the average, minimum, and maximum age of all singers from France?",
  "query": "SELECT avg(age) , min(age) , max(age) FROM singer WHERE country = 'France'"
}
```

### 4.2 系统运行时输入

系统额外还会拿到：

1. 当前数据库文件路径，例如  
   `C:\Users\12240\Desktop\databasePJ\spider\spider\database\spider_data\database\concert_singer\concert_singer.sqlite`
2. 从 SQLite 读出来的 schema 信息。
3. Spider 的 schema 元信息，例如 [tables.json](C:/Users/12240/Desktop/databasePJ/spider/spider/database/spider_data/tables.json:1)

## 5. 第一步：Retriever

文件：

- [retriever.py](C:/Users/12240/Desktop/databasePJ/text2sql-agent/src/text2sql_agent/retriever.py:1)

### 5.1 这一步的目的

在正式分解问题前，先做一轮 schema 和 value 证据检索。

### 5.2 输入

1. `question: str`
2. `schema: SchemaGraph`
3. 可选的 SQLite 数据库访问接口

在这个例子里，输入类似：

```text
Question:
What is the average, minimum, and maximum age of all singers from France?

Schema:
- singer(...)
- concert(...)
- stadium(...)
- singer_in_concert(...)
```

### 5.3 输出

输出类型是 `RetrievalContext`。

在这个例子里，理想输出类似：

```json
{
  "schema_hits": [
    {"table": "singer", "column": "Age", "item_type": "column"},
    {"table": "singer", "column": "Country", "item_type": "column"},
    {"table": "singer", "column": null, "item_type": "table"}
  ],
  "value_hits": [
    {"table": "singer", "column": "Country", "matched_value": "France"}
  ]
}
```

### 5.4 这一步当前的问题

这一步目前是有用的，但能力还比较粗糙。

主要问题：

1. 检索主要还是词项匹配。
2. 能找到相关表列和字面值落点。
3. 但它不能稳定决定“整个 SQL 模板应该是什么”。
4. 它不能真正区分：
   - `count`
   - `avg/min/max`
   - `top-1 order by`
   - `子查询比较平均值`

## 6. 第二步：Decomposer

文件：

- [decomposer.py](C:/Users/12240/Desktop/databasePJ/text2sql-agent/src/text2sql_agent/decomposer.py:1)

### 6.1 这一步的目的

把原始自然语言问题，转换成一个结构化的中间语义表示。

这一步不应该直接生成 SQL。

### 6.2 当前模型实际输入是什么

LLM decomposer 当前会收到这些内容：

1. 问题本身
2. schema summary
3. allowed schema objects
4. foreign keys
5. retrieval context
6. grounding hints
7. fallback heuristic result
8. 严格 JSON 输出规则

在这个例子里，模型看到的输入大致类似：

```text
Question:
What is the average, minimum, and maximum age of all singers from France?

Schema summary:
Table singer: columns=[Singer_ID, Name, Country, Song_Name, Song_release_year, Age, Is_male]
...

Allowed schema objects:
singer: singer.Singer_ID, singer.Name, singer.Country, singer.Song_Name, singer.Song_release_year, singer.Age, singer.Is_male
...

Foreign keys:
...

Retrieval context:
Schema hits:
- singer.Age
- singer.Country
- singer
Value hits:
- France -> singer.Country

Fallback heuristic result:
candidate_tables=['singer']
candidate_columns=['singer.Country', 'singer.Age']
filters=['France']
requires_aggregation=True
...

Rules:
Return one JSON object with exactly these keys:
intent, candidate_tables, candidate_columns, filters, grounded_filters,
requires_aggregation, requires_ordering, requires_nested, notes
```

### 6.3 理想输出

```json
{
  "intent": "text_to_sql",
  "candidate_tables": ["singer"],
  "candidate_columns": ["singer.Age", "singer.Country"],
  "filters": ["France"],
  "grounded_filters": [
    {"table": "singer", "column": "Country", "value": "France"}
  ],
  "requires_aggregation": true,
  "requires_ordering": false,
  "requires_nested": false,
  "notes": [
    "这是一个聚合统计问题。",
    "France 已经对齐到 singer.Country。"
  ]
}
```

### 6.4 这一步当前的问题

这一步当前有两类错误。

#### 错误类型 A：JSON 不完整或不合法

模型有时不能稳定返回一个干净、闭合、纯净的 JSON。

常见原因：

1. 在 JSON 前后多说一句解释。
2. JSON 被截断。
3. 少一个右括号。
4. 少字段，或者字段类型错了。
5. 当前 [llm.py](C:/Users/12240/Desktop/databasePJ/text2sql-agent/src/text2sql_agent/llm.py:79) 的 JSON 提取器比较脆。

这里要特别说明：

问题通常不是“输出长到上万字被截断”。

更准确地说，是这一阶段任务太杂：

1. 要理解问题
2. 要看 schema
3. 要用 retrieval
4. 要做 grounding
5. 还要严格输出 JSON

#### 错误类型 B：虽然 JSON 合法，但语义分解仍然太浅

即使这一步返回了合法 JSON，也可能只做到：

1. 知道要聚合
2. 知道要排序
3. 知道可能需要嵌套

但仍然分不清：

1. `count(*)`
2. `avg/min/max`
3. `按排序取 top-1`
4. `与平均值比较`
5. `set operation`

## 7. 第三步：Planner

文件：

- [planner.py](C:/Users/12240/Desktop/databasePJ/text2sql-agent/src/text2sql_agent/planner.py:1)

### 7.1 这一步的目的

把 decomposition 进一步转换成更接近 SQL 结构的中间计划。

### 7.2 输入

1. `QuestionDecomposition`
2. `SchemaGraph`
3. `AgentTools`

### 7.3 当前输出

当前 `QueryPlan` 现在包含：

```json
{
  "selected_tables": ["singer"],
  "selected_columns": ["singer.Age", "singer.Country"],
  "join_path": [],
  "filters": ["France"],
  "grounded_filters_data": [
    {"table": "singer", "column": "Country", "value": "France"}
  ],
  "aggregation": "auto",
  "group_by": [],
  "having": [],
  "order_by": null,
  "ordering_target": null,
  "ordering_direction": null,
  "limit_value": null,
  "nested_strategy": null,
  "set_operation": null,
  "subquery_goal": null
}
```

### 7.4 最近新增的字段

为了修“第二步太弱”这个问题，当前已经新增了这些结构字段：

1. `group_by`
2. `having`
3. `ordering_target`
4. `ordering_direction`
5. `limit_value`
6. `set_operation`
7. `subquery_goal`

见：

1. [models.py](C:/Users/12240/Desktop/databasePJ/text2sql-agent/src/text2sql_agent/models.py:72)
2. [planner.py](C:/Users/12240/Desktop/databasePJ/text2sql-agent/src/text2sql_agent/planner.py:233)

### 7.5 这一步当前的问题

这一步目前仍然是主瓶颈之一。

即使 plan 字段变多了，planner 依然经常给出过于泛化的计划。

典型问题：

1. 只知道 `aggregation = auto`，但不知道究竟是：
   - `count`
   - `avg/min/max`
   - `sum`
2. 不能稳定区分：
   - 普通聚合
   - top-1 排序查询
   - 子查询聚合比较
3. plan 仍然不够具体，导致 generator 可以自由漂移。

例如这个问题：

```text
What is the average, minimum, and maximum age of all singers from France?
```

如果 planner 给出这样的 plan：

```json
{
  "selected_tables": ["singer", "concert", "stadium"],
  "aggregation": "auto"
}
```

那这个 plan 从结构上就已经太泛了，后面 generator 很容易走偏。

对于这道题，更合理的计划至少应该接近：

```json
{
  "selected_tables": ["singer"],
  "selected_columns": ["singer.Age", "singer.Country"],
  "filters": ["France"],
  "grounded_filters_data": [
    {"table": "singer", "column": "Country", "value": "France"}
  ],
  "aggregation": "avg_min_max",
  "group_by": [],
  "having": [],
  "order_by": null,
  "limit_value": null,
  "nested_strategy": null
}
```

## 8. 第四步：SQL Generator

文件：

- [sql_generator.py](C:/Users/12240/Desktop/databasePJ/text2sql-agent/src/text2sql_agent/sql_generator.py:1)

### 8.1 这一步的目的

根据 `QueryPlan` 生成可执行 SQLite SQL。

### 8.2 输入

1. `QueryPlan`
2. `SchemaGraph`

### 8.3 当前规则 fallback 的理想输出

对上面的例子，理想情况下应该生成：

```sql
SELECT AVG(singer.Age), MIN(singer.Age), MAX(singer.Age)
FROM singer
WHERE singer.Country = 'France'
```

### 8.4 LLM generator 的输入

当前 LLM generator 会收到：

1. Question
2. 完整 `QueryPlan`
3. Schema summary
4. Allowed schema objects
5. Foreign keys
6. Fallback SQL
7. 一组约束规则

### 8.5 理想输出

```json
{
  "sql": "SELECT AVG(singer.Age), MIN(singer.Age), MAX(singer.Age) FROM singer WHERE singer.Country = 'France'",
  "rationale": "使用 singer 作为唯一主表，对 Age 做三种聚合，并用 Country 过滤 France。"
}
```

### 8.6 这一步当前的问题

这是目前最明显的语义错误来源。

典型表现：

1. generator 选择了错误的“整体 SQL 模板”。
2. 它会把一些中等难度问题塌缩成：
   - 通用 `COUNT(*)`
   - 无关的多表 join
3. 它会受到当前数据库高频模板影响，导致套错题型。

已经观察到的错误输出包括：

```sql
SELECT COUNT(*)
FROM singer
JOIN singer_in_concert ON singer_in_concert.Singer_ID = singer.Singer_ID
JOIN concert ON singer_in_concert.concert_ID = concert.concert_ID
JOIN stadium ON concert.Stadium_ID = stadium.Stadium_ID
```

但 gold 实际上是：

```sql
SELECT avg(age), min(age), max(age)
FROM singer
WHERE country = 'France'
```

这说明：

不是 schema 不合法，而是 generator 虽然用的是合法表列，但语义模板完全错了。

这一步在示例里，你应该始终做这样的对照：

### 示例题的标准答案

```sql
SELECT avg(age), min(age), max(age)
FROM singer
WHERE country = 'France'
```

### 示例题的错误预测（框架曾经出现过）

```sql
SELECT COUNT(*)
FROM singer
JOIN singer_in_concert ON singer_in_concert.Singer_ID = singer.Singer_ID
JOIN concert ON singer_in_concert.concert_ID = concert.concert_ID
JOIN stadium ON concert.Stadium_ID = stadium.Stadium_ID
```

### 这个错误说明了什么

1. 表都是合法的
2. SQL 也可能可执行
3. 但语义模板完全错了
4. 说明不是“语法问题”，而是“plan 不够具体 + generator 套错模板”

## 9. 第五步：Validation 和 Execution

相关文件：

1. [tools.py](C:/Users/12240/Desktop/databasePJ/text2sql-agent/src/text2sql_agent/tools.py:1)
2. [verifier.py](C:/Users/12240/Desktop/databasePJ/text2sql-agent/src/text2sql_agent/verifier.py:1)

### 9.1 这一步的目的

先检查 SQL 结构是否合理，再执行 SQL。

### 9.2 输入

1. SQL 候选
2. 当前数据库 schema 和连接

### 9.3 输出

Validation 输出大概类似：

```json
{
  "ok": true,
  "issues": []
}
```

Execution 输出大概类似：

```json
{
  "ok": true,
  "sql": "...",
  "rows": [...]
}
```

### 9.4 这一步当前的问题

Validation 很有用，但能力有限。

它能发现：

1. 表不存在
2. 列不存在
3. SQL 执行报错

它不能发现：

1. SQL 虽然可执行，但语义是错的
2. 聚合模板选错了
3. 目标列选错了
4. 多连了表但依然合法

## 10. 第六步：Repairer

文件：

- [repairer.py](C:/Users/12240/Desktop/databasePJ/text2sql-agent/src/text2sql_agent/repairer.py:1)

### 10.1 这一步的目的

在 SQL 执行失败后，尝试修复 SQL。

### 10.2 输入

1. 原始 SQL
2. 执行错误信息
3. 当前 plan
4. schema

### 10.3 输出

```json
{
  "original_sql": "...",
  "repaired_sql": "...",
  "reason": "..."
}
```

### 10.4 这一步当前的问题

Repair 触发条件太窄。

它主要在以下情况触发：

1. SQL 执行失败
2. 有 schema 级别错误

它几乎不能解决以下情况：

1. SQL 可以执行
2. 但语义错了

所以当前 repair 对整体分数帮助不大。

## 11. 当前评测结果概况

最近一次 20 条评测结果在：

1. [summary.json](C:/Users/12240/Desktop/databasePJ/text2sql-agent/runs/dev_llm/summary.json:1)
2. [evaluation_stdout.txt](C:/Users/12240/Desktop/databasePJ/text2sql-agent/runs/dev_llm/evaluation_stdout.txt:1)

结果是：

1. `sample_count = 20`
2. `Execution Accuracy = 0.550`
3. `Exact Match = 0.550`

难度分布：

1. `easy = 4`，准确率 `1.000`
2. `medium = 14`，准确率 `0.429`
3. `hard = 2`，准确率 `0.500`
4. `extra = 0`

这说明：

1. 简单题系统已经能做得比较稳。
2. 中等难度开始仍然容易选错 SQL 模板。
3. 当前最主要的问题已经不是“能不能执行”，而是“整体 SQL 结构是否选对”。

## 12. 当前最主要的问题总结

当前框架最主要的问题是：

1. 第二步 decomposition 有时不能稳定返回干净 JSON。
2. 第三步 planning 对复杂 SQL 的结构建模还不够具体。
3. 第四步 generation 仍然经常漂移到错误的全局模板。
4. repair 只能修执行错误，修不了语义错误。

## 13. 你接下来最适合分析什么

如果你要手工分析失败样本，最建议先看 [records.json](C:/Users/12240/Desktop/databasePJ/text2sql-agent/runs/dev_llm/records.json:1) 里的这些部分：

1. `decomposition`  
   看问题是否被正确拆解成表、列、值、结构需求。

2. `plan`  
   看 planner 是否把题型表达得足够具体。

3. `react_trace`  
   看有哪些数据库工具证据被调用，planner 是否真的利用了这些证据。

4. `sql_candidate`  
   看 generator 是不是遵守了 plan，还是自己漂移了。

5. `execution`  
   看 SQL 是执行失败，还是执行成功但语义错。

## 14. 人工分析时建议问自己的问题

当你看一条失败样本时，可以依次问：

1. decomposition 有没有选对主表？
2. decomposition 有没有选对目标列？
3. value grounding 有没有把值挂到正确列？
4. planner 有没有识别出正确的 SQL 结构类型？
5. generator 是遵守了 plan，还是忽略了 plan？
6. 这个错误是格式问题，还是语义问题？
7. SQL 如果执行成功了，它是不是仍然逻辑上错误？

## 15. 建议你在每条失败样本上额外补一列

你后面自己分析时，建议每条失败样本都固定写出这三项：

1. 原问题
2. 标准答案（gold SQL）
3. 当前预测答案（pred SQL）

格式建议如下：

```text
问题：
What is the average, minimum, and maximum age of all singers from France?

标准答案：
SELECT avg(age), min(age), max(age)
FROM singer
WHERE country = 'France'

当前预测：
SELECT COUNT(*)
FROM singer
JOIN singer_in_concert ON singer_in_concert.Singer_ID = singer.Singer_ID
JOIN concert ON singer_in_concert.concert_ID = concert.concert_ID
JOIN stadium ON concert.Stadium_ID = stadium.Stadium_ID

错误定位：
1. decomposition 基本正确 / 错误
2. plan 是否把 aggregation 具体化
3. generator 是否套错模板
4. execution 是否可执行但语义错误
```
