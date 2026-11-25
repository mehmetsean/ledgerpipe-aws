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
