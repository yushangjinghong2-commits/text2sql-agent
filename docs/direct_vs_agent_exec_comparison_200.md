# Direct-only 与 Agent 框架在 200 条 Spider Dev 样本上的对比

## 1. 评测设置

- 数据集：`Spider dev` 前 **200** 条样本
- 评测标准：**DIN-SQL 风格执行正确率**
- 评测脚本：`test-suite-sql-eval/evaluation.py --etype exec`

本次对比的两个系统：

1. **Agent 框架**
   - 输出目录：[dev_llm_200](C:/Users/12240/Desktop/databasePJ/text2sql-agent/runs/dev_llm_200:1)
   - 推理路径：`retrieval -> router -> direct/pipeline -> validation -> execution -> repair`
2. **Direct-only 基线**
   - 输出目录：[dev_direct_only_200](C:/Users/12240/Desktop/databasePJ/text2sql-agent/runs/dev_direct_only_200:1)
   - 强制所有问题都走 `direct` 路线，不允许升级到 `pipeline`

---

## 2. 各难度得分对比

### 2.1 表格

| 难度 | 样本数 | Agent EX | Direct-only EX | 差值 |
|---|---:|---:|---:|---:|
| easy | 41 | 0.927 | 0.902 | +0.025 |
| medium | 84 | 0.857 | 0.595 | +0.262 |
| hard | 35 | 0.771 | 0.543 | +0.228 |
| extra | 40 | 0.625 | 0.375 | +0.250 |
| all | 200 | 0.810 | 0.605 | +0.205 |

### 2.2 Mermaid 柱状图

```mermaid
xychart-beta
    title "200 条 Spider Dev 样本上的 DIN-SQL 执行正确率"
    x-axis ["easy", "medium", "hard", "extra", "all"]
    y-axis "Execution Accuracy" 0 --> 1.0
    bar "Agent" [0.927, 0.857, 0.771, 0.625, 0.810]
    bar "Direct-only" [0.902, 0.595, 0.543, 0.375, 0.605]
```

---

## 3. 总体结论

- 在 **easy** 上，`direct-only` 已经表现不错，两者差距较小：`0.927 vs 0.902`
- 从 **medium** 开始，Agent 框架明显优于 Direct-only
- 提升最明显的是：
  - `medium`：`+0.262`
  - `extra`：`+0.250`
  - `hard`：`+0.228`

这说明：

- 简单问题往往可以直接依赖“问题 + 检索到的相关 schema/value 上下文”生成 SQL
- 但在更复杂的问题上，Agent 框架中的：
  - 路由
  - 结构化分解
  - 规划
  - 更受约束的 SQL 生成

能够稳定提升最终执行正确率

---

## 4. 一个 extra 难度的对比例子：Direct 失败，但 Agent 成功

### 4.1 基本信息

- 样本下标：`25`
- 数据库：`concert_singer`
- Spider 难度：**extra**
- 问题：

```text
What is the name and capacity of the stadium with the most concerts after 2013 ?
```

- 标准答案（gold SQL）：

```sql
select t2.name ,  t2.capacity
from concert as t1
join stadium as t2 on t1.stadium_id = t2.stadium_id
where t1.year > 2013
group by t2.stadium_id
order by count(*) desc
limit 1
```

### 4.2 单样本 DIN-SQL 执行结果

- Agent 框架：**成功**
- Direct-only：**失败**

这个结论是通过 `test-suite-sql-eval --etype exec` 对这条样本单独评出来的。

---

## 5. Agent 框架在该样本上的各阶段输出

来源：
- [dev_llm_200/records.json](C:/Users/12240/Desktop/databasePJ/text2sql-agent/runs/dev_llm_200/records.json:1)

### 5.1 路由输出

```json
{
  "route": "pipeline",
  "reason": "Multiple relevant tables were retrieved, so join-aware planning is safer.",
  "confidence": 0.75,
  "relevant_tables": ["stadium", "singer"]
}
```

解释：
- 路由器认为这是一个不适合直接生成的复杂问题
- 因为检索结果显示存在多表相关性，需要更安全的 join-aware 推理

### 5.2 检索输出

来自 `plan.react_trace -> retrieve_context` 的关键信息：

```json
{
  "schema_hits": [
    {"item_id": "table:stadium", "score": 3.0},
    {"item_id": "column:stadium.Capacity", "score": 2.2},
    {"item_id": "column:stadium.Name", "score": 2.2},
    {"item_id": "column:singer.Name", "score": 1.2},
    {"item_id": "column:stadium.Average", "score": 1.2}
  ],
  "value_hits": []
}
```

解释：
- 问题强烈命中了 `stadium`、`Name`、`Capacity`
- 但没有直接值命中（例如没有显式字符串如 `'France'`）

### 5.3 分解结果

```json
{
  "candidate_tables": ["concert", "stadium"],
  "candidate_columns": [
    "stadium.Name",
    "stadium.Capacity",
    "concert.Year",
    "concert.Stadium_ID",
    "concert.concert_ID"
  ],
  "filters": ["2013"],
  "requires_aggregation": true,
  "requires_ordering": true,
  "requires_nested": false
}
```

解释：
- 系统识别出了两个关键表：`concert` 和 `stadium`
- 识别出显式条件值：`2013`
- 识别出该问题需要：
  - 聚合
  - 排序
  - 但不需要子查询嵌套

### 5.4 规划结果

```json
{
  "complexity_label": "NON-NESTED",
  "selected_tables": ["stadium", "concert"],
  "selected_columns": [
    "stadium.Name",
    "stadium.Capacity",
    "concert.concert_ID",
    "concert.Year"
  ],
  "join_path": ["stadium", "concert"],
  "aggregation": "count",
  "order_by": "auto_desc",
  "ordering_target": "concert.concert_ID",
  "ordering_direction": "desc",
  "limit_value": 1,
  "nested_strategy": null
}
```

解释：
- 规划器进一步明确：
  - 这是一个 `NON-NESTED` 的复杂查询
  - 需要统计 `concert` 数量
  - 需要按数量降序排列
  - 最后取 `LIMIT 1`

### 5.5 生成的 SQL

```sql
SELECT stadium.Name, stadium.Capacity
FROM stadium
JOIN concert ON stadium.Stadium_ID = concert.Stadium_ID
WHERE concert.Year > 2013
GROUP BY stadium.Stadium_ID, stadium.Name, stadium.Capacity
ORDER BY COUNT(concert.concert_ID) DESC
LIMIT 1
```

### 5.6 执行结果

```json
{
  "ok": true,
  "rows": [
    ["Somerset Park", 11998]
  ],
  "summary": "Execution succeeded with 1 row(s)."
}
```

### 5.7 Agent 为什么成功

Agent 成功的关键在于它正确识别出：

- 这不是一个简单单表问题
- 需要使用：
  - `concert`
  - `stadium`
  - 基于 `Stadium_ID` 的 join
  - `Year > 2013` 的过滤
  - 以演唱会数量为聚合目标
  - 排序并取前 1 条

因此它被路由到了 `pipeline`，并最终生成了和 gold 语义一致的 SQL。

---

## 6. Direct-only 在同一样本上的输出

来源：
- [dev_direct_only_200/records.json](C:/Users/12240/Desktop/databasePJ/text2sql-agent/runs/dev_direct_only_200/records.json:1)

### 6.1 原始路由建议

即使在 direct-only 运行中，原始路由器其实仍然建议走 `pipeline`：

```json
{
  "route": "pipeline",
  "reason": "Multiple relevant tables were retrieved, so join-aware planning is safer.",
  "confidence": 0.75,
  "relevant_tables": ["stadium", "singer"]
}
```

也就是说：
- 系统本来就知道这题不该直接做
- 只是 direct-only baseline 强行忽略了这个判断

### 6.2 强制 direct 路由

```json
{
  "route": "direct",
  "reason": "Forced direct-only evaluation baseline.",
  "confidence": 1.0,
  "relevant_tables": ["stadium", "singer"]
}
```

### 6.3 检索输出

```json
{
  "schema_hits": [
    {"item_id": "table:stadium", "score": 3.0},
    {"item_id": "column:stadium.Capacity", "score": 2.2},
    {"item_id": "column:stadium.Name", "score": 2.2},
    {"item_id": "column:singer.Name", "score": 1.2}
  ],
  "value_hits": []
}
```

### 6.4 直接生成的 SQL

```sql
SELECT Name, Capacity
FROM stadium
ORDER BY Capacity DESC
LIMIT 1
```

### 6.5 执行结果

```json
{
  "ok": true,
  "rows": [
    ["Hampden Park", 52500]
  ],
  "summary": "Execution succeeded with 1 row(s)."
}
```

### 6.6 Direct-only 为什么失败

这条 SQL 虽然**能执行**，但回答的是错误的问题：

- 它找的是：
  - **容量最大的 stadium**
- 而不是：
  - **2013 年之后举办演唱会最多的 stadium**

所以在 DIN-SQL 的执行评测下：

- **Direct-only = 失败**
- **Agent = 成功**

---

## 7. 案例结论

这个 extra 样本很好地说明了 Agent 框架的价值：

- `direct-only` 可以快速生成一条“看起来合理”的 SQL
- 但在复杂问题上，它会把问题错误地压缩成一个表面相似的简单模板
- Agent 框架成功的原因在于它保留了：
  - 多表意识
  - join 推理
  - 聚合推理
  - 排序/排名意图

可以概括为：

> 对简单问题，direct generation 往往已经足够。  
> 对 harder / extra 的复杂问题，Agent 框架提供了明显的结构性收益。
