output "database_names" {
  description = "Glue database names by layer."
  value       = { for k, d in aws_glue_catalog_database.this : k => d.name }
}

output "table_names" {
  description = "Glue table names by layer."
  value = {
    for layer in ["bronze", "silver"] :
    layer => sort([for k, t in aws_glue_catalog_table.this : t.name if startswith(k, "${layer}/")])
  }
}
