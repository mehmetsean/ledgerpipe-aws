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

run "root_wires_the_modules" {
  command = plan

  assert {
    condition = (
      output.workgroup_name == "ledgerpipe"
      && output.database_names["gold"] == "ledger_gold"
      && output.bucket_names["lake"] == "example-ledgerpipe-lake"
      && length(output.bucket_names) == 4
    )
    error_message = "The root outputs must come from the three modules."
  }

  assert {
    condition     = module.athena.workgroup_name == "ledgerpipe"
    error_message = "The athena module must be wired."
  }
}

run "bucket_prefix_with_capitals_is_rejected" {
  command = plan

  variables {
    bucket_prefix = "Example-Ledgerpipe"
  }

  expect_failures = [var.bucket_prefix]
}

run "bucket_prefix_that_is_too_short_is_rejected" {
  command = plan

  variables {
    bucket_prefix = "ab"
  }

  expect_failures = [var.bucket_prefix]
}
