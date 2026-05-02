# 当前 LLM 框架说明

本文档说明当前 `text2sql-agent` 在 **LLM 模式** 下的整体流程，包括：

- 整体框架
- 各模块顺序
- 每个模块的输入与输出
- 当前 RAG 机制是如何检索的

---

## 1. 总体流程

当前系统的主入口在：

- [agent.py](C:/Users/12240/Desktop/databasePJ/text2sql-agent/src/text2sql_agent/agent.py:1)

整体流程可以概括为：

```text
question
-> schema/value retrieval
-> routing
-> direct path 或 pipeline path
-> validate_sql
-> execute_sql
-> repair if needed
```

也就是说，系统会先判断：

1. 这道题是否可以直接根据自然语言生成 SQL
2. 如果可以，则走 `direct`
3. 如果不可以，则走完整的 `pipeline`

---

## 2. 模块总览

当前框架主要包含以下模块：

1. `db_interface`
2. `schema_graph`
3. `retriever`
4. `router`
5. `decomposer`
6. `planner`
7. `sql_generator`
8. `validate_sql`
9. `execute_sql`
10. `repairer`

其中：

- `direct` 路线不会走完整的 `decomposer + planner`
- `pipeline` 路线会走完整推理链

---

## 3. 各模块说明

### 3.1 `db_interface`

文件：

- [db_interface.py](C:/Users/12240/Desktop/databasePJ/text2sql-agent/src/text2sql_agent/db_interface.py:1)

作用：

- 连接 SQLite 数据库
- 读取表、列、主键、外键
- 执行 SQL
- 支持值采样与值搜索

输入：

- `db_path`

输出：

- 数据库 schema 信息
- SQL 执行结果
- 值检索结果

---

### 3.2 `schema_graph`

文件：

- [schema_graph.py](C:/Users/12240/Desktop/databasePJ/text2sql-agent/src/text2sql_agent/schema_graph.py:1)

作用：

- 把 schema 转成图结构
- 表是节点
- 外键是边
- 支持 join path 查找

输入：

- 数据库 schema

输出：

- `SchemaGraph`

---

### 3.3 `retriever`

文件：

- [retriever.py](C:/Users/12240/Desktop/databasePJ/text2sql-agent/src/text2sql_agent/retriever.py:1)

作用：

- 做轻量 RAG 检索
- 找当前问题相关的表、列和值

输入：

- `question`
- `schema`
- 可选 `db`

输出：

- `RetrievalContext`
  - `schema_hits`
  - `value_hits`

---

### 3.4 `router`

文件：

- [router.py](C:/Users/12240/Desktop/databasePJ/text2sql-agent/src/text2sql_agent/router.py:1)

作用：

- 判断当前问题走：
  - `direct`
  - 还是 `pipeline`

输入：

- `question`
- `schema`
- `retrieval_context`

输出：

- `RoutingDecision`
  - `route`
  - `reason`
  - `confidence`
  - `relevant_tables`
  - `llm_raw_response`

如果 `route = direct`，说明认为可以直接由自然语言生成 SQL。  
如果 `route = pipeline`，说明认为该题需要完整推理链。

---

## 4. direct 路线

### 4.1 适用场景

一般用于：

- 单表查询
- 简单过滤
- 简单聚合
- 简单 `ORDER BY`
- 简单 `LIMIT`

---

### 4.2 `DirectSQLGenerator`

文件：

- [router.py](C:/Users/12240/Desktop/databasePJ/text2sql-agent/src/text2sql_agent/router.py:115)

作用：

- 直接根据自然语言和相关 schema 生成 SQL

输入：

- `question`
- `schema`
- `relevant_tables`

输出：

- `SQLCandidate`
  - `sql`
  - `rationale`
  - `llm_raw_response`

然后继续进入：

- `validate_sql`
- `execute_sql`

如果 direct 路线生成的 SQL 执行失败，系统会自动回退到 `pipeline`。

---

## 5. pipeline 路线

### 5.1 适用场景

一般用于：

- 多表 join
- 嵌套子查询
- `NOT IN / EXISTS / EXCEPT / INTERSECT`
- 聚合比较
- 更复杂的 grouping

---

### 5.2 `decomposer`

文件：

- [decomposer.py](C:/Users/12240/Desktop/databasePJ/text2sql-agent/src/text2sql_agent/decomposer.py:1)

作用：

- 从自然语言问题中抽取数据库相关元素

输入：

- `question`
- `schema`
- `retrieval_context`

输出：

- `QuestionDecomposition`
  - `candidate_tables`
  - `candidate_columns`
  - `filters`
  - `requires_aggregation`
  - `requires_ordering`
  - `requires_nested`
  - `llm_raw_response`

一句话理解：

- 分解是在判断“这道题里提到了哪些表列，像不像聚合/排序/嵌套题”

---

### 5.3 `planner`

文件：

- [planner.py](C:/Users/12240/Desktop/databasePJ/text2sql-agent/src/text2sql_agent/planner.py:1)

作用：

- 决定 SQL 应该采用什么结构

输入：

- `decomposition`
- `schema`

输出：

- `QueryPlan`
  - `complexity_label`
  - `sub_questions`
  - `selected_tables`
  - `selected_columns`
  - `aggregation`
  - `order_by`
  - `ordering_target`
  - `ordering_direction`
  - `limit_value`
  - `nested_strategy`
  - `react_trace`
  - `llm_raw_response`

一句话理解：

- 规划是在决定“这道题最终用什么 SQL 模式来写”

---

### 5.4 `sql_generator`

文件：

- [sql_generator.py](C:/Users/12240/Desktop/databasePJ/text2sql-agent/src/text2sql_agent/sql_generator.py:1)

作用：

- 根据 `QueryPlan` 生成 SQL

输入：

- `plan`
- `schema`

输出：

- `SQLCandidate`
  - `sql`
  - `rationale`
  - `llm_raw_response`

---

## 6. direct 与 pipeline 共用的后半段

### 6.1 `validate_sql`

文件：

- [tools.py](C:/Users/12240/Desktop/databasePJ/text2sql-agent/src/text2sql_agent/tools.py:1)

作用：

- 检查 SQL 是否至少满足基本 schema 合法性

输入：

- `sql`

输出：

- `validation result`
  - `ok`
  - `issues`
  - `referenced_tables`

---

### 6.2 `execute_sql`

文件：

- [verifier.py](C:/Users/12240/Desktop/databasePJ/text2sql-agent/src/text2sql_agent/verifier.py:1)

作用：

- 在 SQLite 中真正执行 SQL

输入：

- `SQLCandidate`

输出：

- `ExecutionResult`
  - `ok`
  - `rows`
  - `error`

---

### 6.3 `repairer`

文件：

- [repairer.py](C:/Users/12240/Desktop/databasePJ/text2sql-agent/src/text2sql_agent/repairer.py:1)

作用：

- 如果 SQL 执行失败，尝试修复 SQL

输入：

- `candidate`
- `execution result`
- `plan`
- `schema`

输出：

- `RepairAttempt`
  - `repaired_sql`
  - `reason`
  - `llm_raw_response`

---

## 7. 当前 RAG 机制

当前不是一个完整向量库系统，而是一个 **Text-to-SQL 专用轻量检索层**。

核心模块在：

- [retriever.py](C:/Users/12240/Desktop/databasePJ/text2sql-agent/src/text2sql_agent/retriever.py:1)

当前 RAG 主要包含两类检索池：

1. `Schema Pool`
2. `Value Pool`

---

### 7.1 `Schema Pool`

从数据库 schema 中构造检索项：

- 表级 item
- 列级 item
- 外键级 item

例如：

- `table singer`
- `column singer.Age`
- `foreign key singer_in_concert.Singer_ID joins singer.Singer_ID`

检索方式：

- 词项重叠
- 当前不是 embedding 检索

输出：

- `schema_hits`

---

### 7.2 `Value Pool`

从数据库真实值中做检索。

例如问题中出现：

- `France`
- `2010`
- `CS`

系统会尝试搜索这些值在哪些列里真实存在。

输出：

- `value_hits`

作用：

- 帮助把字面值落到正确列上

---

### 7.3 `RetrievalContext`

最终检索结果会统一封装成：

- `schema_hits`
- `value_hits`

定义在：

- [models.py](C:/Users/12240/Desktop/databasePJ/text2sql-agent/src/text2sql_agent/models.py:1)

---

### 7.4 RAG 结果如何被使用

#### 在 `router`

- 用来判断当前问题是否单表、是否适合 direct

#### 在 `decomposer`

- 用来辅助抽取：
  - `candidate_tables`
  - `candidate_columns`

#### 在 `planner`

- 用来辅助判断：
  - 是否多表
  - 是否需要 nested

#### 在 `generator`

- 用来减少模型对 schema 的瞎猜
- 帮助值 grounding

---

## 8. 一句话总结

当前这套 LLM 框架的核心思想是：

**先通过 RAG 检索当前数据库中与问题相关的表、列和值，再由路由模块决定是直接生成 SQL 还是进入完整 pipeline；如果进入 pipeline，则依次经过 decomposition、planning、generation、validation、execution 和 repair。**

