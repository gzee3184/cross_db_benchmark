# Benchmark Datasets: BIRD and TEND

## 1. Introduction

This document describes two database benchmark datasets:
1. **BIRD** (BIg Bench for Large-scale Database Grounded Text-to-SQLs)
2. **TEND** (Text-to-NoSQL Document Benchmark for MongoDB)

This document uses Simplified Technical English (ASD-STE100). The sentences are short, clear, and direct. You do not need prior knowledge of this repository to understand this document.

---

## 2. BIRD Dataset (Relational SQL)

### 2.1 Overview
BIRD is a benchmark dataset for relational databases. It evaluates how well an automated system can convert a natural language question into a Structured Query Language (SQL) statement. 

* **Database Engine**: SQLite
* **Data Model**: Relational model (tables, rows, columns)
* **Target Query Language**: SQLite dialect of SQL
* **Total Questions (Development Set)**: 1,534 questions across 11 public evaluation databases
* **Primary Task**: Read a question and generate a `SELECT` statement that returns the correct table of data.

### 2.2 File Organization
In the BIRD dataset, files are organized as follows:

```
datasets/bird-dev/
├── dev.json                  # Questions, ground-truth SQL, and metadata
├── dev_databases/            # Directory containing SQLite databases
│   ├── california_schools/
│   │   ├── california_schools.sqlite   # SQLite database file
│   │   └── schema.json                 # Descriptions of tables and columns
│   ├── financial/
│   │   └── financial.sqlite
│   └── ... (9 other databases)
```

### 2.3 Structure of Each Question Record
Each entry in `dev.json` contains the following fields:

| Field Name | Type | Description |
|---|---|---|
| `question_id` (or `bird_index`) | Integer | Unique identifier for the question. |
| `db_id` | String | Name of the SQLite database. |
| `question` | String | The natural language question asked by a user. |
| `evidence` | String | External domain knowledge or business formula needed to answer correctly (for example: `"Active members = status is 'A'"`). |
| `SQL` | String | The ground-truth reference SQL query. |
| `difficulty` | String | Difficulty rating assigned by human annotators: `simple`, `moderate`, or `challenging`. |

#### Example Record:
```json
{
  "question_id": 54,
  "db_id": "california_schools",
  "question": "Please specify all of the schools and their related mailing zip codes that are under Avetik Atoian's administration.",
  "evidence": "",
  "SQL": "SELECT School, MailZip FROM schools WHERE AdmFName1 = 'Avetik' AND AdmLName1 = 'Atoian'",
  "difficulty": "simple"
}
```

### 2.4 Relational Schema Characteristics
BIRD databases follow standard relational design:
1. **Tables**: Data is stored in two-dimensional tables with rows and columns.
2. **Primary and Foreign Keys**: Tables link to each other through explicit foreign key relationships (for example, `schools.CDSCode = satscores.cds`).
3. **Flat Column Types**: Columns contain scalar values (text, integer, real numbers, or dates formatted as strings).
4. **Relational Operations**: Queries use standard SQL clauses:
   * `SELECT`: Specifies columns to retrieve.
   * `FROM` and `JOIN`: Connects multiple tables.
   * `WHERE`: Filters rows by specific values.
   * `GROUP BY` and `HAVING`: Groups rows and calculates aggregate values (like `SUM`, `AVG`, `COUNT`).
   * `ORDER BY` and `LIMIT`: Sorts and limits the number of output rows.

### 2.5 Evaluation Metric
* **Execution Accuracy (EX)**: 
  The generated SQL query is executed on the SQLite database. The output table is compared directly with the output table from the ground-truth SQL query. If both result sets contain the exact same rows and columns, the query is marked correct (`EX = 1.0`). If the sets differ or if the query causes a syntax error, it is marked incorrect (`EX = 0.0`).

---

## 3. TEND Dataset (Document NoSQL / MongoDB)

### 3.1 Overview
TEND is a benchmark dataset for document-oriented NoSQL databases. It evaluates how well an automated system can convert a natural language question into a MongoDB Query Language (MQL) aggregation pipeline.

* **Database Engine**: MongoDB
* **Data Model**: Document model (collections, JSON/BSON documents, nested arrays, dynamic keys)
* **Target Query Language**: MongoDB Query Language (`db.<collection>.aggregate([...])`)
* **Total Questions (Development Set)**: 1,210 questions across 11 MongoDB databases
* **Primary Task**: Read a question and generate an aggregation pipeline that returns the correct set of documents.

### 3.2 File Organization
In the TEND dataset, files are organized as follows:

```
TEND/
├── TEND.json                 # Questions, ground-truth MQL, and identifiers
└── databases/ (MongoDB)      # Databases loaded into MongoDB service
    ├── tend_v2_card_games
    ├── tend_v2_financial
    ├── tend_v2_california_schools
    ├── tend_v2_student_club
    └── ... (7 other databases)
```

### 3.3 Structure of Each Question Record
Each entry in `TEND.json` contains the following fields:

| Field Name | Type | Description |
|---|---|---|
| `record_id` | Integer | Unique identifier for the question. |
| `db_id` | String | Name of the database without the prefix (for example, `financial`). |
| `NLQ` | String | Formal natural language question with explicit schema constraints and output specifications. |
| `NLQ_colloquial` | String | Informal, conversational version of the natural language question. |
| `MQL` | String | The ground-truth reference MongoDB aggregation pipeline string. |

#### Example Record:
```json
{
  "record_id": 87075,
  "db_id": "debit_card_specializing",
  "NLQ": "Find the top 19 combinations of customer segment, year, and month with the highest total consumption, considering only those customer-month records where the consumption reaches at least 500. Show the segment, year, month number, number of customer-months, and total consumption for each group, sorted primarily by total consumption descending, and then by segment, year, month number, and customer-months ascending.",
  "NLQ_colloquial": "I want to see the top 19 segment-year-month groups with the most consumption, but only include months where the per-customer consumption is 500 or more. Sort them from highest to lowest total consumption. Also list how many customer-months are in each group.",
  "MQL": "db.fuel_customer_spend_profiles.aggregate([{\"$project\":{\"segment\":\"$identity.segment.value\",\"customer_id\":\"$identity.customer_id\",\"months\":{\"$objectToArray\":{\"$ifNull\":[\"$spend.consumption_by_month\",{}]}}}},{\"$unwind\":\"$months\"},{\"$match\":{\"months.v.consumption_total\":{\"$gte\":500}}},{\"$group\":{\"_id\":{\"segment\":\"$segment\",\"year\":\"$months.v.year\",\"month_number\":\"$months.v.month_number\"},\"customer_months\":{\"$sum\":1},\"consumption_total\":{\"$sum\":\"$months.v.consumption_total\"}}},{\"$project\":{\"_id\":0,\"segment\":\"$_id.segment\",\"year\":\"$_id.year\",\"month_number\":\"$_id.month_number\",\"customer_months\":1,\"consumption_total\":1}},{\"$sort\":{\"consumption_total\":-1,\"segment\":1,\"year\":1,\"month_number\":1,\"customer_months\":1}},{\"$limit\":19}])"
}
```

### 3.4 Document Schema Characteristics
TEND databases use rich document patterns:
1. **Collections**: A database contains collections (similar to tables in SQL, but schema-flexible).
2. **Nested Objects (Sub-documents)**: A document field can contain another JSON object (for example, `"identity": { "name": "Alpha", "id": 12 }`). Nested fields are addressed using dot notation (`identity.name`).
3. **Arrays of Objects**: Documents frequently contain lists of items (for example, `"events": [ {"name": "talk", "cost": 100}, {"name": "dinner", "cost": 250} ]`).
4. **Dynamic Key Maps**: Some dictionaries have keys generated from user data (for example, `"consumption_by_month": { "2012-01": 500, "2012-02": 320 }`). In MQL, queries must use the `$objectToArray` operator to convert these maps into searchable key-value pairs (`k` and `v`).
5. **Aggregation Pipeline Stages**: Queries execute as a linear sequence of transformations:
   * `$match`: Filters documents (similar to `WHERE` in SQL).
   * `$project` and `$addFields`: Calculates, reshapes, or renames fields.
   * `$unwind`: Deconstructs an array field from the input documents to output a document for each element.
   * `$group`: Aggregates documents by an `_id` expression (similar to `GROUP BY` in SQL).
   * `$lookup`: Performs a left outer join to an unsharded collection in the same database.
   * `$sort` and `$limit`: Reorders and truncates the result set.

### 3.5 Evaluation Metrics
* **Execution Accuracy (`EXC`)**:
  The candidate pipeline is executed on the live MongoDB database. The output documents are cleaned (BSON dates converted to ISO strings, float values rounded to 6 decimal places). If the output documents match the ground-truth documents as an exact multiset (order-insensitive set equality), the query scores `EXC = 1.0`.
* **Execution F1 (`EXF1`)**:
  Computes the harmonic mean of precision and recall over document overlap between the predicted result and gold result.
* **Outcome Classification**:
  Each execution is categorized into diagnostic buckets:
  * `correct`: Exact set match with ground truth.
  * `value_mismatch`: Valid syntax and execution, but returned documents have different values.
  * `empty`: Query executed without error but returned zero documents.
  * `exec_error`: Runtime database error (for example, calling `$unwind` on a scalar, or unknown aggregation operators).
  * `invalid`: Pipeline string could not be parsed as valid JSON/MQL syntax.
  * `gold_unscorable`: The ground-truth reference query failed live execution.

---

## 4. Key Differences Between BIRD and TEND

The following table summarizes the structural differences between BIRD and TEND:

| Feature | BIRD Benchmark | TEND Benchmark |
|---|---|---|
| **Database Paradigm** | Relational Database Management System (RDBMS) | Document-oriented NoSQL Database |
| **Storage Engine** | SQLite (embedded file-based database) | MongoDB (network database service) |
| **Primary Data Unit** | Tables with fixed rows and columns | Collections with flexible JSON/BSON documents |
| **Schema Structure** | Flat, normalized 2D tables | Hierarchical, denormalized, nested trees |
| **Relationships** | Explicit Foreign Keys between tables | Embedded sub-documents, nested arrays, and `$lookup` |
| **Dynamic Fields** | Not present; column names are fixed in schema | Dynamic-key maps requiring `$objectToArray` |
| **Target Query Language** | SQL (`SELECT ... FROM ... JOIN ... WHERE`) | MQL (`db.<collection>.aggregate([ ... ])`) |
| **Execution Model** | Declarative statement | Procedural multi-stage transformation pipeline |
| **Evaluation Set Size** | 1,534 questions across 11 databases | 1,210 questions across 11 databases |
| **Primary Metric** | Execution Accuracy (EX) | Execution Accuracy (EXC) + Execution F1 (EXF1) |

### 4.1 Why the Difference Matters for Systems
1. **The Representation Gap**:
   In relational databases (BIRD), database schemas can be shown as flat `CREATE TABLE` text statements. LLMs easily understand these flat representations. In document databases (TEND), documents contain nested lists and dynamic dictionaries. A flat prompt cannot describe these shapes easily.
2. **Array Unwinding**:
   Relational SQL uses declarative joins (`JOIN table2 ON ...`). MongoDB requires procedural array expansion (`$unwind`). An incorrect `$unwind` path causes runtime aggregation exceptions.
3. **Data Type Preservation**:
   Relational databases cast data types cleanly in SQL (`CAST(x AS REAL)`). MongoDB pipelines must handle BSON types (like `ISODate`, `ObjectId`, and nested lists) directly inside pipeline expressions (`$dateToString`, `$substrCP`).

---

## 5. Summary of Databases Included

Both benchmarks evaluate against 11 database domains:

1. `california_schools`: Educational testing scores, districts, and school demographic records.
2. `card_games`: Trading card game cards, expansions, sets, and rarity attributes.
3. `codebase_community`: Developer community threads, questions, tags, and user reputations.
4. `debit_card_specializing`: Fuel customer transactions, station spend profiles, and consumption logs.
5. `european_football_2`: European soccer match results, player speed ratings, and team lineups.
6. `financial`: Banking accounts, loans, transaction cash flows, and regional district summaries.
7. `formula_1`: Motor racing grand prix results, constructors, drivers, and pit stop times.
8. `student_club`: University student club budgets, event attendance, and member roles.
9. `superhero`: Superhero attributes, comic publisher universes, and power classifications.
10. `thrombosis_prediction`: Medical patient profiles, laboratory panels, and longitudinal blood readings.
11. `toxicology`: Chemical molecule graphs, molecular components, and chemical bond tests.
