locals {
  layout = jsondecode(file("${path.module}/tables.json"))

  databases = toset(["bronze", "silver", "gold"])

  tables = merge(
    { for t in local.layout.bronze : "bronze/${t.name}" => merge(t, { layer = "bronze" }) },
    { for t in local.layout.silver : "silver/${t.name}" => merge(t, { layer = "silver" }) },
  )
}

resource "aws_glue_catalog_database" "this" {
  for_each = local.databases

  name        = "ledger_${each.key}"
  description = "ledgerpipe ${each.key} layer"
}

resource "aws_glue_catalog_table" "this" {
  for_each = local.tables

  database_name = aws_glue_catalog_database.this[each.value.layer].name
  name          = each.value.name
  table_type    = "EXTERNAL_TABLE"

  parameters = merge(
    { EXTERNAL = "TRUE" },
    each.value.layer == "bronze" ? { "skip.header.line.count" = "1", classification = "csv" } : { classification = "parquet" },
  )

  storage_descriptor {
    location      = "s3://${var.lake_bucket}/${each.value.layer}/${each.value.name}/"
    input_format  = each.value.layer == "bronze" ? "org.apache.hadoop.mapred.TextInputFormat" : "org.apache.hadoop.hive.ql.io.parquet.MapredParquetInputFormat"
    output_format = each.value.layer == "bronze" ? "org.apache.hadoop.hive.ql.io.HiveIgnoreKeyTextOutputFormat" : "org.apache.hadoop.hive.ql.io.parquet.MapredParquetOutputFormat"

    ser_de_info {
      serialization_library = each.value.layer == "bronze" ? "org.apache.hadoop.hive.serde2.OpenCSVSerde" : "org.apache.hadoop.hive.ql.io.parquet.serde.ParquetHiveSerDe"
      parameters            = each.value.layer == "bronze" ? { "separatorChar" = ",", "quoteChar" = "\"", "escapeChar" = "\\" } : { "serialization.format" = "1" }
    }

    dynamic "columns" {
      for_each = each.value.columns

      content {
        name = columns.value.name
        type = columns.value.type
      }
    }
  }

  dynamic "partition_keys" {
    for_each = each.value.partition_keys

    content {
      name = partition_keys.value.name
      type = partition_keys.value.type
    }
  }
}
