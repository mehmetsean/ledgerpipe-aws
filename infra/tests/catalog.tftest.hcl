mock_provider "aws" {}

variables {
  lake_bucket = "example-ledgerpipe-lake"
}

run "three_databases" {
  command = plan

  module {
    source = "./modules/catalog"
  }

  assert {
    condition = (
      length(aws_glue_catalog_database.this) == 3
      && aws_glue_catalog_database.this["bronze"].name == "ledger_bronze"
      && aws_glue_catalog_database.this["silver"].name == "ledger_silver"
      && aws_glue_catalog_database.this["gold"].name == "ledger_gold"
    )
    error_message = "Expected the ledger_bronze, ledger_silver and ledger_gold databases."
  }
}

run "ten_tables_per_layer_and_no_gold_tables" {
  command = plan

  module {
    source = "./modules/catalog"
  }

  assert {
    condition = (
      length([for k in keys(aws_glue_catalog_table.this) : k if startswith(k, "bronze/")]) == 10
      && length([for k in keys(aws_glue_catalog_table.this) : k if startswith(k, "silver/")]) == 10
      && length(aws_glue_catalog_table.this) == 20
    )
    error_message = "Expected ten bronze and ten silver tables, and none in gold."
  }
}

run "bronze_journal_lines_keeps_memo_in_place" {
  command = plan

  module {
    source = "./modules/catalog"
  }

  assert {
    condition = (
      length(aws_glue_catalog_table.this["bronze/journal_lines"].storage_descriptor[0].columns) == 13
      && [for c in aws_glue_catalog_table.this["bronze/journal_lines"].storage_descriptor[0].columns : c.name][8] == "memo"
      && [for c in aws_glue_catalog_table.this["bronze/journal_lines"].storage_descriptor[0].columns : c.name][9] == "source_type"
      && contains([for c in aws_glue_catalog_table.this["silver/journal_lines"].storage_descriptor[0].columns : c.name], "memo")
    )
    error_message = "Bronze journal_lines has 13 columns and memo is the ninth, because the CSV SerDe reads by position."
  }
}

run "silver_journal_lines_is_partitioned_by_period" {
  command = plan

  module {
    source = "./modules/catalog"
  }

  assert {
    condition = (
      length(aws_glue_catalog_table.this["silver/journal_lines"].partition_keys) == 1
      && one(aws_glue_catalog_table.this["silver/journal_lines"].partition_keys).name == "period"
      && !contains([for c in aws_glue_catalog_table.this["silver/journal_lines"].storage_descriptor[0].columns : c.name], "period")
    )
    error_message = "silver journal_lines must have the single partition key period, and not repeat it as a column."
  }

  assert {
    condition = alltrue([
      for k, t in aws_glue_catalog_table.this :
      length(t.partition_keys) == 0 if k != "silver/journal_lines"
    ])
    error_message = "Only silver journal_lines is partitioned."
  }
}

run "table_locations_use_the_lake_bucket" {
  command = plan

  module {
    source = "./modules/catalog"
  }

  assert {
    condition = (
      aws_glue_catalog_table.this["bronze/vendors"].storage_descriptor[0].location == "s3://example-ledgerpipe-lake/bronze/vendors/"
      && aws_glue_catalog_table.this["silver/vendors"].storage_descriptor[0].location == "s3://example-ledgerpipe-lake/silver/vendors/"
      && aws_glue_catalog_table.this["bronze/journal_lines"].storage_descriptor[0].location == "s3://example-ledgerpipe-lake/bronze/journal_lines/"
      && aws_glue_catalog_table.this["silver/journal_lines"].storage_descriptor[0].location == "s3://example-ledgerpipe-lake/silver/journal_lines/"
    )
    error_message = "Table locations must be s3://<lake>/<layer>/<table>/."
  }

  assert {
    condition = alltrue([
      for k, t in aws_glue_catalog_table.this :
      t.storage_descriptor[0].location == "s3://example-ledgerpipe-lake/${k}/"
    ])
    error_message = "Every table location must be the lake bucket plus <layer>/<table>/."
  }
}

run "bronze_is_csv_and_silver_is_parquet" {
  command = plan

  module {
    source = "./modules/catalog"
  }

  assert {
    condition = (
      aws_glue_catalog_table.this["bronze/vendors"].storage_descriptor[0].ser_de_info[0].serialization_library == "org.apache.hadoop.hive.serde2.OpenCSVSerde"
      && aws_glue_catalog_table.this["bronze/vendors"].parameters["skip.header.line.count"] == "1"
      && aws_glue_catalog_table.this["silver/vendors"].storage_descriptor[0].ser_de_info[0].serialization_library == "org.apache.hadoop.hive.ql.io.parquet.serde.ParquetHiveSerDe"
    )
    error_message = "Bronze tables read CSV with a header line, silver tables read Parquet."
  }
}

run "silver_column_types_are_pinned" {
  command = plan

  module {
    source = "./modules/catalog"
  }

  assert {
    condition     = { for c in aws_glue_catalog_table.this["silver/chart_of_accounts"].storage_descriptor[0].columns : c.name => c.type } == { account_id = "string", account_name = "string", account_type = "string", normal_balance = "string", role = "string" }
    error_message = "silver chart_of_accounts column names and types must match the Parquet schema."
  }

  assert {
    condition     = { for c in aws_glue_catalog_table.this["silver/journal_lines"].storage_descriptor[0].columns : c.name => c.type } == { line_id = "string", je_id = "string", line_no = "bigint", posting_date = "date", account_id = "string", debit_cents = "bigint", credit_cents = "bigint", memo = "string", source_type = "string", source_id = "string", created_by = "string", approved_by = "string" }
    error_message = "silver journal_lines column names and types must match the Parquet schema."
  }

  assert {
    condition     = { for c in aws_glue_catalog_table.this["silver/vendors"].storage_descriptor[0].columns : c.name => c.type } == { vendor_id = "string", vendor_name = "string", category = "string", terms_days = "bigint" }
    error_message = "silver vendors column names and types must match the Parquet schema."
  }

  assert {
    condition     = { for c in aws_glue_catalog_table.this["silver/ap_invoices"].storage_descriptor[0].columns : c.name => c.type } == { invoice_id = "string", vendor_id = "string", invoice_number = "string", invoice_date = "date", due_date = "date", amount_cents = "bigint", expense_account_id = "string", je_id = "string", created_by = "string", approved_by = "string" }
    error_message = "silver ap_invoices column names and types must match the Parquet schema."
  }

  assert {
    condition     = { for c in aws_glue_catalog_table.this["silver/ap_payments"].storage_descriptor[0].columns : c.name => c.type } == { payment_id = "string", vendor_id = "string", invoice_id = "string", payment_date = "date", amount_cents = "bigint", method = "string", je_id = "string", created_by = "string", approved_by = "string" }
    error_message = "silver ap_payments column names and types must match the Parquet schema."
  }

  assert {
    condition     = { for c in aws_glue_catalog_table.this["silver/customers"].storage_descriptor[0].columns : c.name => c.type } == { customer_id = "string", customer_name = "string", terms_days = "bigint" }
    error_message = "silver customers column names and types must match the Parquet schema."
  }

  assert {
    condition     = { for c in aws_glue_catalog_table.this["silver/ar_invoices"].storage_descriptor[0].columns : c.name => c.type } == { invoice_id = "string", customer_id = "string", invoice_number = "string", invoice_date = "date", due_date = "date", amount_cents = "bigint", je_id = "string", created_by = "string" }
    error_message = "silver ar_invoices column names and types must match the Parquet schema."
  }

  assert {
    condition     = { for c in aws_glue_catalog_table.this["silver/ar_receipts"].storage_descriptor[0].columns : c.name => c.type } == { receipt_id = "string", customer_id = "string", invoice_id = "string", receipt_date = "date", amount_cents = "bigint", je_id = "string", created_by = "string" }
    error_message = "silver ar_receipts column names and types must match the Parquet schema."
  }

  assert {
    condition     = { for c in aws_glue_catalog_table.this["silver/bank_transactions"].storage_descriptor[0].columns : c.name => c.type } == { bank_txn_id = "string", bank_date = "date", amount_cents = "bigint", ref_type = "string", ref_id = "string" }
    error_message = "silver bank_transactions column names and types must match the Parquet schema."
  }

  assert {
    condition     = { for c in aws_glue_catalog_table.this["silver/reconciling_items"].storage_descriptor[0].columns : c.name => c.type } == { month_end = "date", item_type = "string", ref_type = "string", ref_id = "string", gl_date = "date", bank_date = "date", amount_cents = "bigint" }
    error_message = "silver reconciling_items column names and types must match the Parquet schema."
  }
}

run "bronze_columns_are_all_strings" {
  command = plan

  module {
    source = "./modules/catalog"
  }

  assert {
    condition = alltrue([
      for k, t in aws_glue_catalog_table.this :
      length(t.storage_descriptor[0].columns) > 0 && alltrue([for c in t.storage_descriptor[0].columns : c.type == "string"])
      if startswith(k, "bronze/")
    ])
    error_message = "Every bronze column is a string, because the CSV SerDe reads text."
  }
}

run "silver_partition_key_type" {
  command = plan

  module {
    source = "./modules/catalog"
  }

  assert {
    condition     = one(aws_glue_catalog_table.this["silver/journal_lines"].partition_keys).type == "string"
    error_message = "The period partition key is a string."
  }
}

run "table_formats_and_parameters" {
  command = plan

  module {
    source = "./modules/catalog"
  }

  assert {
    condition = alltrue([
      for k, t in aws_glue_catalog_table.this :
      t.table_type == "EXTERNAL_TABLE" && t.parameters["EXTERNAL"] == "TRUE"
    ])
    error_message = "Every table is an external table with EXTERNAL = TRUE."
  }

  assert {
    condition = alltrue([
      for k, t in aws_glue_catalog_table.this :
      t.storage_descriptor[0].input_format == "org.apache.hadoop.mapred.TextInputFormat"
      && t.storage_descriptor[0].output_format == "org.apache.hadoop.hive.ql.io.HiveIgnoreKeyTextOutputFormat"
      && t.parameters["classification"] == "csv"
      && t.storage_descriptor[0].ser_de_info[0].parameters == tomap({ "separatorChar" = ",", "quoteChar" = "\"", "escapeChar" = "\\" })
      && t.parameters["skip.header.line.count"] == "1"
      if startswith(k, "bronze/")
    ])
    error_message = "Bronze tables use the text input and output formats, the csv classification and the OpenCSV separator settings."
  }

  assert {
    condition = alltrue([
      for k, t in aws_glue_catalog_table.this :
      t.storage_descriptor[0].input_format == "org.apache.hadoop.hive.ql.io.parquet.MapredParquetInputFormat"
      && t.storage_descriptor[0].output_format == "org.apache.hadoop.hive.ql.io.parquet.MapredParquetOutputFormat"
      && t.parameters["classification"] == "parquet"
      && t.storage_descriptor[0].ser_de_info[0].parameters == tomap({ "serialization.format" = "1" })
      && !contains(keys(t.parameters), "skip.header.line.count")
      if startswith(k, "silver/")
    ])
    error_message = "Silver tables use the Parquet formats, the parquet classification and no header skip."
  }

  assert {
    condition = (
      aws_glue_catalog_database.this["bronze"].description == "ledgerpipe bronze layer"
      && aws_glue_catalog_database.this["silver"].description == "ledgerpipe silver layer"
      && aws_glue_catalog_database.this["gold"].description == "ledgerpipe gold layer"
    )
    error_message = "Database descriptions name the layer."
  }

  assert {
    condition = alltrue([
      for k, t in aws_glue_catalog_table.this :
      t.database_name == "ledger_${split("/", k)[0]}"
    ])
    error_message = "Each table lives in the database of its layer."
  }
}
