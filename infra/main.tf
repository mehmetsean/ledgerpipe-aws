provider "aws" {
  region = var.region

  default_tags {
    tags = merge({ project = "ledgerpipe" }, var.tags)
  }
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
