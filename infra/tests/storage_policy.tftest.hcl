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

run "access_log_statement_is_scoped_to_this_account_and_these_buckets" {
  command = plan

  module {
    source = "./modules/storage"
  }

  override_resource {
    target          = aws_s3_bucket.this["landing"]
    override_during = plan
    values          = { arn = "arn:aws:s3:::example-ledgerpipe-landing" }
  }

  override_resource {
    target          = aws_s3_bucket.this["lake"]
    override_during = plan
    values          = { arn = "arn:aws:s3:::example-ledgerpipe-lake" }
  }

  override_resource {
    target          = aws_s3_bucket.this["athena-results"]
    override_during = plan
    values          = { arn = "arn:aws:s3:::example-ledgerpipe-athena-results" }
  }

  override_resource {
    target          = aws_s3_bucket.this["access-logs"]
    override_during = plan
    values          = { arn = "arn:aws:s3:::example-ledgerpipe-access-logs" }
  }

  override_data {
    target          = data.aws_caller_identity.current
    override_during = plan
    values          = { account_id = "111122223333" }
  }

  assert {
    condition = alltrue([
      for s in data.aws_iam_policy_document.bucket["access-logs"].statement :
      length(s.condition) == 2
      && length([for c in s.condition : c if c.test == "StringEquals" && c.variable == "aws:SourceAccount" && toset(c.values) == toset(["111122223333"])]) == 1
      && length([for c in s.condition : c if c.test == "ArnLike" && c.variable == "aws:SourceArn" && toset(c.values) == toset(["arn:aws:s3:::example-ledgerpipe-landing", "arn:aws:s3:::example-ledgerpipe-lake", "arn:aws:s3:::example-ledgerpipe-athena-results"])]) == 1
      if s.sid == "AllowServerAccessLogs"
    ])
    error_message = "AllowServerAccessLogs must match aws:SourceAccount with one account and aws:SourceArn with the three logged buckets."
  }

  assert {
    condition = alltrue([
      for s in data.aws_iam_policy_document.bucket["access-logs"].statement :
      s.effect == "Allow" && length(s.resources) == 1 && one(s.resources) == "arn:aws:s3:::example-ledgerpipe-access-logs/logs/*"
      if s.sid == "AllowServerAccessLogs"
    ])
    error_message = "Log delivery may write only under logs/."
  }
}
