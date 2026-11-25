provider "aws" {
  region = var.region

  default_tags {
    tags = merge({ project = "ledgerpipe" }, var.tags)
  }
}

locals {
  function_names = {
    for k in ["on_landing", "quality_gate", "run_report", "copy_to_bronze", "swap_silver"] : k => "ledgerpipe-${k}"
  }

  glue_job_name      = "ledgerpipe-transform"
  state_machine_name = "ledgerpipe-run"
}

module "storage" {
  source = "./modules/storage"

  bucket_prefix          = var.bucket_prefix
  superseded_expiry_days = var.superseded_expiry_days
}

module "catalog" {
  source = "./modules/catalog"

  lake_bucket = module.storage.bucket_names["lake"]
}

module "athena" {
  source = "./modules/athena"

  results_bucket                 = module.storage.bucket_names["athena-results"]
  kms_key_arn                    = module.storage.kms_key_arn
  bytes_scanned_cutoff_per_query = var.bytes_scanned_cutoff_per_query
}

module "iam" {
  source = "./modules/iam"

  landing_bucket     = module.storage.bucket_names["landing"]
  lake_bucket        = module.storage.bucket_names["lake"]
  results_bucket     = module.storage.bucket_names["athena-results"]
  kms_key_arn        = module.storage.kms_key_arn
  function_names     = local.function_names
  glue_job_name      = local.glue_job_name
  state_machine_name = local.state_machine_name
  workgroup_name     = module.athena.workgroup_name
  silver_tables      = module.catalog.table_names["silver"]
}

module "compute" {
  source = "./modules/compute"

  function_names     = local.function_names
  role_arns          = module.iam.role_arns
  glue_job_name      = local.glue_job_name
  landing_bucket     = module.storage.bucket_names["landing"]
  lake_bucket        = module.storage.bucket_names["lake"]
  kms_key_arn        = module.storage.kms_key_arn
  state_machine_arn  = module.iam.state_machine_arn
  log_retention_days = var.log_retention_days
  extra_py_files     = var.glue_extra_py_files
}

module "orchestration" {
  source = "./modules/orchestration"

  landing_bucket     = module.storage.bucket_names["landing"]
  function_arns      = module.compute.function_arns
  role_arn           = module.iam.role_arns["state_machine"]
  state_machine_name = local.state_machine_name
  glue_job_name      = module.compute.glue_job_name
  workgroup_name     = module.athena.workgroup_name
}
