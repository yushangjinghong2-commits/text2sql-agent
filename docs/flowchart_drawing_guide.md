# Text2SQL-Agent 流程图绘制说明

这份文档的目的不是介绍概念，而是**让你可以直接根据本文档画系统流程图**。

建议你画图时分成两部分：

1. **离线准备阶段**
2. **在线推理阶段**

如果你只想画一张总图，也建议至少把这两个阶段用不同颜色或不同区域分开。

---

## 1. 你应该画出的总结构

最推荐的总图结构是：

```text
离线准备阶段
数据库 -> schema读取 -> schema graph -> schema pool / value search能力

在线推理阶段
question -> retrieval -> routing -> direct 或 pipeline -> validate -> execute -> repair
```

也就是说，你的图至少应该包含两大块：

- **数据库知识构建**
- **单题推理执行**

---

## 2. 第一部分：离线准备阶段

这一部分表示“系统如何把数据库变成可检索知识”。

### 2.1 建议画出的节点

按顺序画成：

1. `SQLite Database`
2. `DB Interface`
3. `Schema Graph Builder`
4. `Schema Graph`
5. `Schema Documents / Schema Pool`
6. `Value Search Capability`

### 2.2 节点含义

#### 节点 1：`SQLite Database`
表示真实数据库文件。

输入：
- 无

输出：
- 原始表结构
- 原始数据内容

#### 节点 2：`DB Interface`
表示数据库接口层。

主要作用：
- 读取表名
- 读取列名
- 读取主键
- 读取外键
- 后续支持执行 SQL
- 后续支持搜索值

输入：
- `db_path`

输出：
- schema 信息
- 数据访问能力

#### 节点 3：`Schema Graph Builder`
表示把读取到的 schema 组织成图结构。

主要作用：
- 表作为节点
- 外键作为边
- 建立表与表之间的连接关系

输入：
- schema 信息

输出：
- `SchemaGraph`

#### 节点 4：`Schema Graph`
表示已经构建好的 schema 图。

内容包括：
- tables
- columns
- foreign_keys
- adjacency

图里你可以标成：

```text
Schema Graph
- nodes: tables
- edges: foreign keys
```

#### 节点 5：`Schema Pool`
表示可检索的 schema 文档集合。

主要包含三类 document：
- 表级 document
- 列级 document
- 外键级 document

输入：
- `SchemaGraph`

输出：
- `schema_documents`

#### 节点 6：`Value Search Capability`
表示值检索能力。

这里不是预先构造一个完整 value 库，而是：
- 保留一个“按问题动态搜索值”的能力

输入：
- `DB Interface`

输出：
- `search_value(...)`
- `sample_values(...)`

---

## 3. 第二部分：在线推理阶段

这一部分表示“单个自然语言问题进入系统后，如何流动”。

### 3.1 建议画出的主路径

```text
Question
-> Retrieval
-> Routing
-> Direct Path 或 Pipeline Path
-> Validate SQL
-> Execute SQL
-> Repair if needed
```

---

## 4. Retrieval 部分怎么画

### 4.1 节点名

建议画成一个节点：

- `Retriever`

它的左右输入输出关系建议画成：

```text
Question + Schema Pool + Value Search Capability
-> Retriever
-> RetrievalContext
```

### 4.2 它的输入

Retriever 的输入有 3 个：

1. `question`
2. `Schema Pool`
3. `Value Search Capability`

### 4.3 它的输出

Retriever 输出的是：

- `RetrievalContext`

里面包括两部分：

1. `schema_hits`
2. `value_hits`

### 4.4 图上建议怎么标

你可以在 `RetrievalContext` 旁边标注：

```text
RetrievalContext
- schema_hits
- value_hits
```

---

## 5. Routing 部分怎么画

### 5.1 节点名

建议画成：

- `Routing Agent`

### 5.2 输入

Routing 的输入是：

1. `question`
2. `schema`
3. `RetrievalContext`

### 5.3 输出

Routing 输出：

- `RoutingDecision`

内容包括：

- `route`
- `reason`
- `confidence`
- `relevant_tables`

### 5.4 图上该怎么分叉

从 `Routing Agent` 这个节点分两条箭头：

1. `route = direct`
2. `route = pipeline`

建议你在图上明确标注：

```text
if route = direct -> Direct SQL Generation
if route = pipeline -> Full Pipeline
```

---

## 6. Direct 路线怎么画

### 6.1 节点顺序

建议画成：

```text
RoutingDecision(route=direct)
-> DirectSQLGenerator
-> SQLCandidate
-> Validate SQL
-> Execute SQL
-> if failed: fallback to Pipeline
```

### 6.2 DirectSQLGenerator 的输入

输入：

1. `question`
2. `schema`
3. `relevant_tables`

### 6.3 DirectSQLGenerator 的输出

输出：

- `SQLCandidate`
  - `sql`
  - `rationale`
  - `llm_raw_response`

### 6.4 图上必须体现的一个点

direct 路线不是永远结束。

你要在图上加一条失败回退箭头：

```text
DirectSQLGenerator -> Validate/Execute
if execution failed -> Pipeline
```

这条回退箭头很重要。

---

## 7. Pipeline 路线怎么画

### 7.1 节点顺序

建议画成：

```text
RoutingDecision(route=pipeline)
-> Decomposer
-> QuestionDecomposition
-> Planner
-> QueryPlan
-> SQLGenerator
-> SQLCandidate
-> Validate SQL
-> Execute SQL
-> Repair if needed
```

---

## 8. Decomposer 怎么画

### 8.1 节点名

- `Decomposer`

### 8.2 输入

1. `question`
2. `schema`
3. `RetrievalContext`

### 8.3 输出

- `QuestionDecomposition`

建议在图旁边标这些字段：

```text
QuestionDecomposition
- candidate_tables
- candidate_columns
- filters
- requires_aggregation
- requires_ordering
- requires_nested
```

---

## 9. Planner 怎么画

### 9.1 节点名

- `Planner`

### 9.2 输入

1. `QuestionDecomposition`
2. `schema`

### 9.3 输出

- `QueryPlan`

建议在图旁边标这些字段：

```text
QueryPlan
- complexity_label
- sub_questions
- selected_tables
- selected_columns
- aggregation
- order_by
- ordering_target
- ordering_direction
- limit_value
- nested_strategy
```

### 9.4 Planner 还会记录什么

Planner 还会记录：

- `react_trace`

如果你画的是详细版图，可以从 `Planner` 旁边再接一个小框：

- `ReAct Trace`

---

## 10. SQLGenerator 怎么画

### 10.1 节点名

- `SQLGenerator`

### 10.2 输入

1. `QueryPlan`
2. `schema`

### 10.3 输出

- `SQLCandidate`

字段：

```text
SQLCandidate
- sql
- rationale
- llm_raw_response
```

---

## 11. Validate SQL 怎么画

### 11.1 节点名

- `Validate SQL`

### 11.2 输入

- `sql`

### 11.3 输出

- `validation result`

建议标注：

```text
validation result
- ok
- issues
- referenced_tables
```

### 11.4 注意

这个节点不是最终语义评测，它只是：

- 检查是否是 `SELECT`
- 检查引用表是否存在

所以图上不要把它画成“最终正确性判断”。

---

## 12. Execute SQL 怎么画

### 12.1 节点名

- `Execute SQL`

### 12.2 输入

- `SQLCandidate`

### 12.3 输出

- `ExecutionResult`

字段：

```text
ExecutionResult
- ok
- rows
- error
```

---

## 13. Repair 怎么画

### 13.1 节点名

- `Repairer`

### 13.2 什么时候触发

只有在：

- `execution.ok = false`

时才触发。

### 13.3 输入

1. `candidate`
2. `execution result`
3. `plan`
4. `schema`

### 13.4 输出

- `RepairAttempt`

字段：

```text
RepairAttempt
- repaired_sql
- reason
```

### 13.5 图上怎么连

建议画成：

```text
Execute SQL
-> if ok: End
-> if failed: Repairer
-> Execute SQL again
```

---

## 14. 你画图时必须体现的三条关键数据流

这是最重要的部分。

### 数据流 1：数据库知识流

```text
SQLite Database
-> DB Interface
-> Schema Graph Builder
-> Schema Graph
-> Schema Pool / Value Search Capability
```

这是“知识准备流”。

### 数据流 2：问题推理流

```text
Question
-> Retriever
-> RetrievalContext
-> Routing Agent
-> Direct or Pipeline
```

这是“问题进入系统的推理流”。

### 数据流 3：SQL 验证执行流

```text
SQLCandidate
-> Validate SQL
-> Execute SQL
-> Repair if needed
```

这是“SQL 从生成到执行的流”。

---

## 15. 推荐你画成的最终图结构

如果你只画一张完整图，我建议如下布局：

### 上半部分：数据库知识准备

```text
SQLite Database
   -> DB Interface
   -> Schema Graph Builder
   -> Schema Graph
   -> Schema Pool
   -> Value Search Capability
```

### 下半部分：在线推理

```text
Question
   -> Retriever
   -> RetrievalContext
   -> Routing Agent
      -> DirectSQLGenerator
      -> or
      -> Decomposer -> Planner -> SQLGenerator
   -> Validate SQL
   -> Execute SQL
   -> Repair if needed
```

### direct 分支补一条回退箭头

```text
DirectSQLGenerator
-> Execute SQL
if failed -> Pipeline branch
```

---

## 16. 一句话版本

如果你要在图标题下写一句总说明，可以直接写：

**系统先把数据库构造成可检索的 schema/value 知识，再对输入问题进行检索增强与路由判断；简单题直接生成 SQL，复杂题进入完整推理链，最后统一经过校验、执行与修复。**

