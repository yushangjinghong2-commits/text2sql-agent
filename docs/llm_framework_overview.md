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

### 7.0 RAG 机制是如何创建的

如果从数据流角度看，当前 RAG 不是“直接把问题丢给数据库再返回结果”，而是先把数据库知识整理成可检索结构，再在在线阶段做检索。

可以分成两个层面：

#### A. 离线/预处理层：构造可检索的数据库知识

流程是：

```text
SQLite database
-> db_interface 读取 schema
-> schema_graph 建图
-> retriever 构造 schema documents
-> 保留 value search 能力
```

具体过程如下：

1. `db_interface` 读取数据库结构  
   从 SQLite 中读取：
   - 表名
   - 列名
   - 主键
   - 外键

2. `schema_graph` 把 schema 组织成图  
   - 表是节点
   - 外键是边
   - 后续支持 join path 推理

3. `retriever` 把 schema 拆成 document 集合  
   在 `SchemaValueRetriever._build_schema_documents()` 中，会生成三类可检索项：

   - 表级 document
   - 列级 document
   - 外键级 document

   例如：

   - 表级：
     ```text
     table singer columns Singer_ID Name Country Song_Name Song_release_year Age Is_male
     ```

   - 列级：
     ```text
     column Age in table singer type number qualified singer.Age
     ```

   - 外键级：
     ```text
     foreign key singer_in_concert.Singer_ID joins singer.Singer_ID
     ```

4. `Value Pool` 当前不是预先展开整库所有值  
   当前实现更轻量：
   - 不提前构建一个庞大的值文档库
   - 而是在在线阶段，当问题里出现显式字面值时
   - 通过 `db_interface.search_value()` 动态搜索该值在哪些列中出现

所以当前 RAG 的创建方式是：

- `Schema Pool`：预先构造成可检索 document 集合
- `Value Pool`：保留在线动态搜索能力

---

#### B. 在线阶段：从检索池中取回与问题相关的知识

当收到具体问题时，在线检索流程是：

```text
question
-> tokenize
-> schema retrieval
-> value retrieval
-> RetrievalContext
```

具体过程如下：

1. 对 `question` 做 token 化
2. 和 schema documents 做词项重叠匹配
3. 召回 top-k 的相关表、列、外键项
4. 从问题中抽取显式值，如：
   - `France`
   - `2010`
   - `CS`
5. 用数据库动态搜索这些值在哪些列中出现
6. 最终合并成 `RetrievalContext`

`RetrievalContext` 最终包含：

- `schema_hits`
- `value_hits`

也就是说，RAG 的输出不是自由文本，而是结构化的检索证据。

---

#### 一句话理解当前 RAG 的创建方式

当前 RAG 机制不是通用向量库，而是：

**先把数据库 schema 拆成表/列/外键三类可检索文档，再在在线阶段对问题做词项检索；同时对问题中的显式值做数据库动态搜索，最后组合成 `RetrievalContext` 供后续路由、分解、规划和生成使用。**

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

##  # 1. Schema Pool 有什么用

  ## 它解决的问题

  当用户问一个自然语言问题时，模型首先不知道：

  - 该用哪张表
  - 该用哪一列
  - 多表之间怎么连

  Schema Pool 就是为了解决这个问题。

  ## 它里面放的是什么

  当前你的 Schema Pool 主要包含：

  - 表级 item
  - 列级 item
  - 外键级 item

  例如：

  - table singer
  - column singer.Age
  - column singer.Country
  - foreign key singer_in_concert.Singer_ID joins singer.Singer_ID

  ## 它的作用

  它帮助系统把问题和数据库结构对齐。

  例如问题：

  What is the average age of singers from France?

  Schema Pool 会帮助召回：

  - singer
  - singer.Age
  - singer.Country

  所以它的本质作用是：

  帮助模型知道“该看数据库里的哪些表和列”。

  ———

  # 2. Value Pool 有什么用

  ## 它解决的问题

  很多题里，真正难的不是找表，而是找：

  - 问题里的值应该落到哪一列

  比如：

  - France
  - CS
  - 2010
  - Fall

  模型很容易知道这是个值，但不知道它应该放到：

  - country
  - dept_name
  - year
  - semester

  这时候就需要 Value Pool。

  ## 它里面放的是什么

  你当前实现不是预先把所有值都存起来，而是保留一种能力：

  - 动态搜索某个值在数据库哪些列里真实出现过

  例如问题里有：

  - France

  系统会去数据库里找：

  - 哪些表的哪些列里真的有 France

  可能命中：

  - singer.Country

  ## 它的作用

  它帮助系统把问题里的字面值和数据库里的真实列对齐。

  所以它的本质作用是：

  帮助模型知道“问题里的值应该放到哪个字段里”。
