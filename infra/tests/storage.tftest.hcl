mock_provider "aws" {
  mock_data "aws_iam_policy_document" {
    defaults = {
      json = "{\"Version\":\"2012-10-17\",\"Statement\":[]}"
    }
  }
}

variables {
  bucket_prefix = "example-ledgerpipe"
}

run "four_buckets_with_expected_names" {
  command = plan

  module {
    source = "./modules/storage"
  }

  assert {
    condition = (
      aws_s3_bucket.this["landing"].bucket == "example-ledgerpipe-landing"
      && aws_s3_bucket.this["lake"].bucket == "example-ledgerpipe-lake"
      && aws_s3_bucket.this["athena-results"].bucket == "example-ledgerpipe-athena-results"
      && aws_s3_bucket.this["access-logs"].bucket == "example-ledgerpipe-access-logs"
      && length(aws_s3_bucket.this) == 4
    )
    error_message = "Expected exactly the landing, lake, athena-results and access-logs buckets."
  }
}

run "public_access_blocked" {
  command = plan

  module {
    source = "./modules/storage"
  }

  assert {
    condition     = length(aws_s3_bucket_public_access_block.this) == 4
    error_message = "Every bucket needs a public access block."
  }

  assert {
    condition = alltrue([
      for p in values(aws_s3_bucket_public_access_block.this) :
      p.block_public_acls && p.block_public_policy && p.ignore_public_acls && p.restrict_public_buckets
    ])
    error_message = "All four public access block flags must be true."
  }
}

run "versioning_enabled" {
  command = plan

  module {
    source = "./modules/storage"
  }

  assert {
    condition = (
      length(aws_s3_bucket_versioning.this) == 4
      && alltrue([for v in values(aws_s3_bucket_versioning.this) : v.versioning_configuration[0].status == "Enabled"])
    )
    error_message = "Versioning must be enabled on every bucket."
  }
}

run "kms_encryption_on_data_buckets" {
  command = plan

  module {
    source = "./modules/storage"
  }

  assert {
    condition = alltrue([
      for b in ["landing", "lake", "athena-results"] :
      one(aws_s3_bucket_server_side_encryption_configuration.this[b].rule).apply_server_side_encryption_by_default[0].sse_algorithm == "aws:kms"
      && one(aws_s3_bucket_server_side_encryption_configuration.this[b].rule).bucket_key_enabled
    ])
    error_message = "landing, lake and athena-results must use SSE-KMS with a bucket key."
  }

  assert {
    condition     = one(aws_s3_bucket_server_side_encryption_configuration.this["access-logs"].rule).apply_server_side_encryption_by_default[0].sse_algorithm == "AES256"
    error_message = "access-logs uses SSE-S3, the only default encryption the log delivery target supports."
  }

  assert {
    condition     = length(aws_s3_bucket_server_side_encryption_configuration.this) == 4
    error_message = "Every bucket needs an encryption configuration."
  }
}

run "kms_key_rotates" {
  command = plan

  module {
    source = "./modules/storage"
  }

  assert {
    condition     = aws_kms_key.this.enable_key_rotation
    error_message = "The key must rotate."
  }

  assert {
    condition     = aws_kms_key.this.deletion_window_in_days == 30
    error_message = "The key must keep the longest deletion window."
  }
}

run "every_bucket_has_a_policy" {
  command = plan

  module {
    source = "./modules/storage"
  }

  assert {
    condition     = length(aws_s3_bucket_policy.this) == 4
    error_message = "Every bucket needs a bucket policy."
  }
}

run "one_tls_statement_per_bucket" {
  command = plan

  module {
    source = "./modules/storage"
  }

  assert {
    condition = alltrue([
      for b in keys(aws_s3_bucket.this) :
      length([
        for s in data.aws_iam_policy_document.bucket[b].statement : s
        if s.sid == "DenyInsecureTransport"
      ]) == 1
    ])
    error_message = "Every bucket policy needs exactly one DenyInsecureTransport statement."
  }
}

run "tls_statement_denies_plain_http" {
  command = plan

  module {
    source = "./modules/storage"
  }

  assert {
    condition = alltrue(flatten([
      for b in keys(aws_s3_bucket.this) : [
        for s in data.aws_iam_policy_document.bucket[b].statement :
        s.effect == "Deny"
        && contains(s.actions, "s3:*")
        && contains(one(s.principals).identifiers, "*")
        && one(s.condition).test == "Bool"
        && one(s.condition).variable == "aws:SecureTransport"
        && contains(one(s.condition).values, "false")
        if s.sid == "DenyInsecureTransport"
      ]
    ]))
    error_message = "The TLS statement must deny every principal when aws:SecureTransport is false."
  }
}

run "wildcard_actions_only_in_deny" {
  command = plan

  module {
    source = "./modules/storage"
  }

  assert {
    condition = alltrue(flatten([
      for b in keys(aws_s3_bucket.this) : [
        for s in data.aws_iam_policy_document.bucket[b].statement :
        s.effect == "Deny" || !anytrue([for a in s.actions : strcontains(a, "*")])
      ]
    ]))
    error_message = "Only a Deny statement may use a wildcard action."
  }

  assert {
    condition = alltrue([
      for s in data.aws_iam_policy_document.key.statement :
      !anytrue([for a in s.actions : strcontains(a, "*")])
    ])
    error_message = "The key policy must name every action."
  }
}

run "logs_bucket_accepts_only_log_delivery" {
  command = plan

  module {
    source = "./modules/storage"
  }

  assert {
    condition = length([
      for s in data.aws_iam_policy_document.bucket["access-logs"].statement :
      s if s.sid == "AllowServerAccessLogs"
      && length(s.actions) == 1 && contains(s.actions, "s3:PutObject")
      && contains(one(s.principals).identifiers, "logging.s3.amazonaws.com")
    ]) == 1
    error_message = "access-logs must allow only s3:PutObject from the log delivery service."
  }

  assert {
    condition = alltrue([
      for b in ["landing", "lake", "athena-results"] :
      alltrue([for s in data.aws_iam_policy_document.bucket[b].statement : s.effect == "Deny"])
    ])
    error_message = "Only access-logs has an allow statement."
  }

  assert {
    condition     = length(aws_s3_bucket_logging.this) == 3 && !contains(keys(aws_s3_bucket_logging.this), "access-logs")
    error_message = "landing, lake and athena-results log to access-logs, and access-logs does not log to itself."
  }
}

run "tls_version_at_least_1_2" {
  command = plan

  module {
    source = "./modules/storage"
  }

  assert {
    condition = alltrue(flatten([
      for b in keys(aws_s3_bucket.this) : [
        for s in data.aws_iam_policy_document.bucket[b].statement :
        s.effect == "Deny"
        && one(s.condition).test == "NumericLessThan"
        && one(s.condition).variable == "s3:TlsVersion"
        && contains(one(s.condition).values, "1.2")
        if s.sid == "DenyOldTlsVersions"
      ]
    ]))
    error_message = "The TLS version statement must deny when s3:TlsVersion is below 1.2."
  }

  assert {
    condition = alltrue([
      for b in keys(aws_s3_bucket.this) :
      length([for s in data.aws_iam_policy_document.bucket[b].statement : s if s.sid == "DenyOldTlsVersions"]) == 1
    ])
    error_message = "Every bucket policy needs exactly one DenyOldTlsVersions statement."
  }
}

run "bucket_owner_enforced" {
  command = plan

  module {
    source = "./modules/storage"
  }

  assert {
    condition = (
      length(aws_s3_bucket_ownership_controls.this) == 4
      && alltrue([for o in values(aws_s3_bucket_ownership_controls.this) : one(o.rule).object_ownership == "BucketOwnerEnforced"])
    )
    error_message = "Every bucket must use BucketOwnerEnforced, so ACLs are off."
  }
}

run "landing_sends_events_to_eventbridge" {
  command = plan

  module {
    source = "./modules/storage"
  }

  assert {
    condition     = aws_s3_bucket_notification.landing.eventbridge
    error_message = "EventBridge notifications must be on for landing."
  }
}

run "lifecycle_never_expires_a_batch_prefix_by_age" {
  command = plan

  module {
    source = "./modules/storage"
  }

  assert {
    condition = alltrue(flatten([
      for b, c in aws_s3_bucket_lifecycle_configuration.this : [
        for r in c.rule :
        length(r.expiration) == 0 || (
          contains(["athena-results", "access-logs"], b)
          ? one(r.filter).prefix == (b == "athena-results" ? "results/" : "logs/")
          : (length(one(r.filter).tag) == 1 && one(one(r.filter).tag).key == "superseded" && one(one(r.filter).tag).value == "true")
        )
      ]
    ]))
    error_message = "Current objects may expire only by the superseded=true tag, or under results/ and logs/."
  }

  assert {
    condition = alltrue([
      for r in aws_s3_bucket_lifecycle_configuration.this["landing"].rule :
      length(r.expiration) == 0
    ])
    error_message = "No landing rule may expire a current object."
  }

  assert {
    condition     = length([for r in aws_s3_bucket_lifecycle_configuration.this["lake"].rule : r if length(r.expiration) > 0]) == 1
    error_message = "The lake needs exactly one rule that expires current objects."
  }

  assert {
    condition = alltrue([
      for r in aws_s3_bucket_lifecycle_configuration.this["lake"].rule :
      length(r.expiration) == 0 || (
        one(r.expiration).days == 7
        && length(one(r.filter).tag) == 1
        && one(one(r.filter).tag).key == "superseded"
        && one(one(r.filter).tag).value == "true"
      )
    ])
    error_message = "The lake rule that expires objects after 7 days must filter on the tag superseded=true."
  }

  assert {
    condition = alltrue([
      for r in local.rules["lake"] :
      r.expire_days == null || (r.prefix == null && r.tag)
    ])
    error_message = "The lake rule that expires objects must have no prefix and must use the tag filter."
  }

  assert {
    condition = alltrue([
      for r in aws_s3_bucket_lifecycle_configuration.this["athena-results"].rule :
      r.id == "abort-incomplete-uploads" || one(r.filter).prefix == "results/"
    ])
    error_message = "Every athena-results rule except the upload cleanup must be limited to results/."
  }

  assert {
    condition = alltrue([
      for r in aws_s3_bucket_lifecycle_configuration.this["access-logs"].rule :
      r.id == "abort-incomplete-uploads" || one(r.filter).prefix == "logs/"
    ])
    error_message = "Every access-logs rule except the upload cleanup must be limited to logs/."
  }

  assert {
    condition = alltrue([
      for b in keys(aws_s3_bucket.this) :
      anytrue([
        for r in aws_s3_bucket_lifecycle_configuration.this[b].rule :
        length(r.noncurrent_version_expiration) == 1 && one(r.noncurrent_version_expiration).noncurrent_days > 0
      ])
    ])
    error_message = "Every bucket needs a noncurrent version rule."
  }
}

run "lifecycle_values_are_pinned" {
  command = plan

  module {
    source = "./modules/storage"
  }

  assert {
    condition = alltrue([
      for b, c in aws_s3_bucket_lifecycle_configuration.this :
      one([for r in c.rule : r if r.id == "abort-incomplete-uploads"]).abort_incomplete_multipart_upload[0].days_after_initiation == 7
    ])
    error_message = "Incomplete multipart uploads must be aborted after 7 days on every bucket."
  }

  assert {
    condition = (
      one([for r in aws_s3_bucket_lifecycle_configuration.this["athena-results"].rule : r if r.id == "old-query-results"]).noncurrent_version_expiration[0].noncurrent_days == 1
      && one([for r in aws_s3_bucket_lifecycle_configuration.this["athena-results"].rule : r if r.id == "old-query-results"]).expiration[0].days == 30
    )
    error_message = "Athena results expire after 30 days and noncurrent versions after 1 day."
  }

  assert {
    condition = (
      one([for r in aws_s3_bucket_lifecycle_configuration.this["access-logs"].rule : r if r.id == "old-logs"]).expiration[0].days == 90
      && one([for r in aws_s3_bucket_lifecycle_configuration.this["access-logs"].rule : r if r.id == "old-logs"]).noncurrent_version_expiration[0].noncurrent_days == 30
    )
    error_message = "Access logs expire after 90 days and noncurrent versions after 30 days."
  }

  assert {
    condition = (
      one([for r in aws_s3_bucket_lifecycle_configuration.this["landing"].rule : r if r.id == "noncurrent-versions"]).noncurrent_version_expiration[0].noncurrent_days == 30
      && one([for r in aws_s3_bucket_lifecycle_configuration.this["lake"].rule : r if r.id == "noncurrent-versions"]).noncurrent_version_expiration[0].noncurrent_days == 30
      && one([for r in aws_s3_bucket_lifecycle_configuration.this["lake"].rule : r if r.id == "superseded-objects"]).expiration[0].days == 7
    )
    error_message = "Landing and lake keep noncurrent versions 30 days, superseded objects go after 7 days."
  }

  assert {
    condition = (
      length(aws_s3_bucket_lifecycle_configuration.this["landing"].rule) == 2
      && length(aws_s3_bucket_lifecycle_configuration.this["lake"].rule) == 3
      && length(aws_s3_bucket_lifecycle_configuration.this["athena-results"].rule) == 2
      && length(aws_s3_bucket_lifecycle_configuration.this["access-logs"].rule) == 2
      && alltrue([for c in values(aws_s3_bucket_lifecycle_configuration.this) : alltrue([for r in c.rule : r.status == "Enabled"])])
    )
    error_message = "Rule counts per bucket are fixed and every rule is enabled."
  }
}

run "lifecycle_follows_the_variables" {
  command = plan

  module {
    source = "./modules/storage"
  }

  variables {
    superseded_expiry_days   = 3
    noncurrent_expiry_days   = 11
    query_result_expiry_days = 12
    access_log_expiry_days   = 13
  }

  assert {
    condition = (
      one([for r in aws_s3_bucket_lifecycle_configuration.this["lake"].rule : r if r.id == "superseded-objects"]).expiration[0].days == 3
      && one([for r in aws_s3_bucket_lifecycle_configuration.this["landing"].rule : r if r.id == "noncurrent-versions"]).noncurrent_version_expiration[0].noncurrent_days == 11
      && one([for r in aws_s3_bucket_lifecycle_configuration.this["athena-results"].rule : r if r.id == "old-query-results"]).expiration[0].days == 12
      && one([for r in aws_s3_bucket_lifecycle_configuration.this["access-logs"].rule : r if r.id == "old-logs"]).expiration[0].days == 13
      && one([for r in aws_s3_bucket_lifecycle_configuration.this["access-logs"].rule : r if r.id == "old-logs"]).noncurrent_version_expiration[0].noncurrent_days == 11
    )
    error_message = "Every expiry must follow its variable."
  }
}

run "log_prefix_names_the_source_bucket" {
  command = plan

  module {
    source = "./modules/storage"
  }

  assert {
    condition = (
      aws_s3_bucket_logging.this["landing"].target_prefix == "logs/landing/"
      && aws_s3_bucket_logging.this["lake"].target_prefix == "logs/lake/"
      && aws_s3_bucket_logging.this["athena-results"].target_prefix == "logs/athena-results/"
    )
    error_message = "Each bucket must log under logs/<role>/."
  }
}

run "access_logs_bucket_has_no_bucket_key" {
  command = plan

  module {
    source = "./modules/storage"
  }

  assert {
    condition     = !one(aws_s3_bucket_server_side_encryption_configuration.this["access-logs"].rule).bucket_key_enabled
    error_message = "SSE-S3 on access-logs must not use a bucket key."
  }

  assert {
    condition = alltrue([
      for b in ["landing", "lake", "athena-results"] :
      length(one(aws_s3_bucket_server_side_encryption_configuration.this[b].rule).apply_server_side_encryption_by_default) == 1
    ])
    error_message = "Every data bucket needs one default encryption block."
  }
}

run "key_policy_trusts_the_account_root" {
  command = plan

  module {
    source = "./modules/storage"
  }

  assert {
    condition = alltrue([
      for s in data.aws_iam_policy_document.key.statement :
      s.effect == "Allow"
      && length(s.principals) == 1
      && one(s.principals).type == "AWS"
      && length(one(s.principals).identifiers) == 1
      && endswith(one(one(s.principals).identifiers), ":root")
      && startswith(one(one(s.principals).identifiers), "arn:")
      && s.resources == toset(["*"])
    ])
    error_message = "Both key policy statements must trust the account root principal."
  }

  assert {
    condition = (
      length(data.aws_iam_policy_document.key.statement) == 2
      && length([for s in data.aws_iam_policy_document.key.statement : s if s.sid == "AccountAdministration"]) == 1
      && length([for s in data.aws_iam_policy_document.key.statement : s if s.sid == "AccountDelegatesUse"]) == 1
    )
    error_message = "The key policy has exactly an administration and a use statement."
  }

  assert {
    condition = (
      one([for s in data.aws_iam_policy_document.key.statement : s if s.sid == "AccountDelegatesUse"]).actions == toset([
        "kms:Decrypt", "kms:Encrypt", "kms:GenerateDataKey", "kms:GenerateDataKeyWithoutPlaintext", "kms:ReEncryptFrom", "kms:ReEncryptTo",
      ])
      && !contains(one([for s in data.aws_iam_policy_document.key.statement : s if s.sid == "AccountAdministration"]).actions, "kms:Decrypt")
      && one([for s in data.aws_iam_policy_document.key.statement : s if s.sid == "AccountAdministration"]).actions == toset([
        "kms:CancelKeyDeletion", "kms:CreateAlias", "kms:DeleteAlias", "kms:DescribeKey", "kms:DisableKey", "kms:DisableKeyRotation",
        "kms:EnableKey", "kms:EnableKeyRotation", "kms:GetKeyPolicy", "kms:GetKeyRotationStatus", "kms:ListAliases", "kms:ListResourceTags",
        "kms:PutKeyPolicy", "kms:ScheduleKeyDeletion", "kms:TagResource", "kms:UntagResource", "kms:UpdateAlias", "kms:UpdateKeyDescription",
      ])
    )
    error_message = "The use statement holds the six data actions and the administration statement holds exactly the 18 named actions."
  }
}

run "key_and_alias_settings" {
  command = plan

  module {
    source = "./modules/storage"
  }

  assert {
    condition     = aws_kms_key.this.description == "ledgerpipe data key" && aws_kms_alias.this.name == "alias/example-ledgerpipe-ledgerpipe"
    error_message = "The key description and alias name are fixed."
  }
}
