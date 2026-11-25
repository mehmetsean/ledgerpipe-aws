mock_provider "aws" {}

mock_provider "archive" {
  mock_data "archive_file" {
    defaults = {
      output_path         = "/tmp/ledgerpipe.zip"
      output_base64sha256 = "c29tZWhhc2g="
      output_md5          = "d41d8cd98f00b204e9800998ecf8427e"
    }
  }
}

variables {
  landing_bucket    = "example-ledgerpipe-landing"
  lake_bucket       = "example-ledgerpipe-lake"
  kms_key_arn       = "arn:aws:kms:us-east-1:111122223333:key/00000000-0000-0000-0000-000000000000"
  state_machine_arn = "arn:aws:states:us-east-1:111122223333:stateMachine:ledgerpipe-run"
  glue_job_name     = "ledgerpipe-transform"

  function_names = {
    on_landing     = "ledgerpipe-on_landing"
    quality_gate   = "ledgerpipe-quality_gate"
    run_report     = "ledgerpipe-run_report"
    copy_to_bronze = "ledgerpipe-copy_to_bronze"
    swap_silver    = "ledgerpipe-swap_silver"
  }

  role_arns = {
    on_landing     = "arn:aws:iam::111122223333:role/ledgerpipe-on_landing"
    quality_gate   = "arn:aws:iam::111122223333:role/ledgerpipe-quality_gate"
    run_report     = "arn:aws:iam::111122223333:role/ledgerpipe-run_report"
    copy_to_bronze = "arn:aws:iam::111122223333:role/ledgerpipe-copy_to_bronze"
    swap_silver    = "arn:aws:iam::111122223333:role/ledgerpipe-swap_silver"
    glue           = "arn:aws:iam::111122223333:role/ledgerpipe-transform"
  }
}

run "five_functions_with_the_right_handler_runtime_and_role" {
  command = plan

  module {
    source = "./modules/compute"
  }

  assert {
    condition     = toset(keys(aws_lambda_function.this)) == toset(["on_landing", "quality_gate", "run_report", "copy_to_bronze", "swap_silver"])
    error_message = "There must be exactly the five functions."
  }

  assert {
    condition = alltrue([
      for k, f in aws_lambda_function.this :
      f.runtime == "python3.12"
      && f.handler == "ledgerpipe.handlers.${k}.handler"
      && f.function_name == "ledgerpipe-${k}"
      && f.role == "arn:aws:iam::111122223333:role/ledgerpipe-${k}"
      && f.filename == data.archive_file.code.output_path && endswith(f.filename, "ledgerpipe.zip")
      && f.source_code_hash == "c29tZWhhc2g=" && f.source_code_hash == data.archive_file.code.output_base64sha256
    ])
    error_message = "Each function runs python3.12, has its own handler and role and uses the zip."
  }

  assert {
    condition = (
      aws_lambda_function.this["on_landing"].handler == "ledgerpipe.handlers.on_landing.handler"
      && aws_lambda_function.this["swap_silver"].handler == "ledgerpipe.handlers.swap_silver.handler"
    )
    error_message = "Handler paths are module dotted paths."
  }

  assert {
    condition = jsonencode({ for k, f in aws_lambda_function.this : k => { memory_size = f.memory_size, timeout = f.timeout } }) == jsonencode({
      on_landing     = { memory_size = 256, timeout = 60 }
      quality_gate   = { memory_size = 512, timeout = 240 }
      run_report     = { memory_size = 256, timeout = 30 }
      copy_to_bronze = { memory_size = 256, timeout = 120 }
      swap_silver    = { memory_size = 256, timeout = 240 }
    })
    error_message = "Memory and timeout must be pinned for each function."
  }

  assert {
    condition     = alltrue([for k, f in aws_lambda_function.this : f.timeout < 300 && f.timeout > 0])
    error_message = "A function must time out before the 300 second limit of its state."
  }
}

run "every_function_gets_both_bucket_names" {
  command = plan

  module {
    source = "./modules/compute"
  }

  assert {
    condition = alltrue([
      for k, f in aws_lambda_function.this :
      f.environment[0].variables["LANDING_BUCKET"] == "example-ledgerpipe-landing"
      && f.environment[0].variables["LAKE_BUCKET"] == "example-ledgerpipe-lake"
    ])
    error_message = "Every function needs LANDING_BUCKET and LAKE_BUCKET."
  }

  assert {
    condition = (
      jsonencode(aws_lambda_function.this["on_landing"].environment[0].variables) == jsonencode({
        LANDING_BUCKET    = "example-ledgerpipe-landing"
        LAKE_BUCKET       = "example-ledgerpipe-lake"
        STATE_MACHINE_ARN = "arn:aws:states:us-east-1:111122223333:stateMachine:ledgerpipe-run"
      })
    )
    error_message = "on_landing also needs STATE_MACHINE_ARN, and nothing else."
  }

  assert {
    condition = alltrue([
      for k, f in aws_lambda_function.this :
      jsonencode(f.environment[0].variables) == jsonencode({
        LANDING_BUCKET = "example-ledgerpipe-landing"
        LAKE_BUCKET    = "example-ledgerpipe-lake"
      }) if k != "on_landing"
    ])
    error_message = "The other four functions get exactly the two bucket names."
  }
}

run "glue_job_is_a_python_shell_with_the_lake_bucket" {
  command = plan

  module {
    source = "./modules/compute"
  }

  assert {
    condition = (
      aws_glue_job.transform.name == "ledgerpipe-transform"
      && aws_glue_job.transform.role_arn == "arn:aws:iam::111122223333:role/ledgerpipe-transform"
      && aws_glue_job.transform.command[0].name == "pythonshell"
      && aws_glue_job.transform.command[0].python_version == "3.9"
      && aws_glue_job.transform.command[0].script_location == "s3://example-ledgerpipe-lake/code/glue_job.py"
      && aws_glue_job.transform.max_capacity == 0.0625
      && aws_glue_job.transform.glue_version == "3.0"
    )
    error_message = "The job is a Python 3.9 shell job that runs code/glue_job.py from the lake bucket."
  }

  assert {
    condition = jsonencode(aws_glue_job.transform.default_arguments) == jsonencode({
      "--extra-py-files" = "s3://example-ledgerpipe-lake/code/ledgerpipe.zip"
      "--LAKE_BUCKET"    = "example-ledgerpipe-lake"
    })
    error_message = "The job gets the code zip and LAKE_BUCKET."
  }

  assert {
    condition     = aws_glue_job.transform.timeout == 60 && aws_glue_job.transform.execution_property[0].max_concurrent_runs == 1
    error_message = "The job times out after 60 minutes, the 3600 seconds of the Transform state, and runs once at a time."
  }

  assert {
    condition = (
      aws_s3_object.script.bucket == "example-ledgerpipe-lake"
      && aws_s3_object.script.key == "code/glue_job.py"
      && aws_s3_object.code.key == "code/ledgerpipe.zip"
      && aws_s3_object.code.kms_key_id == var.kms_key_arn
      && aws_s3_object.script.kms_key_id == var.kms_key_arn
      && aws_s3_object.script.kms_key_id == "arn:aws:kms:us-east-1:111122223333:key/00000000-0000-0000-0000-000000000000"
    )
    error_message = "The script and the zip go to code/ in the lake bucket, encrypted with the key."
  }

  assert {
    condition     = aws_s3_object.code.force_destroy != true && aws_s3_object.script.force_destroy != true
    error_message = "The zip and the script never set force_destroy to true."
  }
}

run "uploads_change_when_the_files_change" {
  command = plan

  module {
    source = "./modules/compute"
  }

  assert {
    condition     = aws_s3_object.code.source_hash == "d41d8cd98f00b204e9800998ecf8427e" && aws_s3_object.code.source_hash == data.archive_file.code.output_md5
    error_message = "The zip upload is tied to the md5 of the archive."
  }

  assert {
    condition     = endswith(aws_s3_object.script.source, "src/ledgerpipe/glue_job.py") && aws_s3_object.script.source_hash == filemd5(aws_s3_object.script.source)
    error_message = "The script upload is tied to the md5 of src/ledgerpipe/glue_job.py."
  }
}

run "outputs_name_the_job_and_hash_the_zip" {
  command = plan

  module {
    source = "./modules/compute"
  }

  assert {
    condition     = output.glue_job_name == "ledgerpipe-transform" && output.glue_job_name == aws_glue_job.transform.name
    error_message = "The output glue_job_name is the name of the Glue job."
  }

  assert {
    condition     = output.code_hash == data.archive_file.code.output_base64sha256 && output.code_hash == "c29tZWhhc2g=" && output.code_hash != var.glue_job_name
    error_message = "The output code_hash is the base64 SHA-256 of the archive."
  }
}

run "extra_wheels_are_added_to_the_glue_arguments" {
  command = plan

  module {
    source = "./modules/compute"
  }

  variables {
    extra_py_files = ["s3://example-ledgerpipe-lake/code/pyarrow.whl"]
  }

  assert {
    condition     = aws_glue_job.transform.default_arguments["--extra-py-files"] == "s3://example-ledgerpipe-lake/code/ledgerpipe.zip,s3://example-ledgerpipe-lake/code/pyarrow.whl"
    error_message = "Extra files follow the code zip, separated by a comma."
  }
}

run "zip_holds_the_python_package_only" {
  command = plan

  module {
    source = "./modules/compute"
  }

  assert {
    condition     = length(data.archive_file.code.source) > 0 && alltrue([for s in data.archive_file.code.source : startswith(s.filename, "ledgerpipe/") && endswith(s.filename, ".py") && !strcontains(s.filename, "__pycache__")])
    error_message = "The zip holds only .py files under ledgerpipe/."
  }

  assert {
    condition = alltrue([
      for f in [
        "ledgerpipe/__init__.py",
        "ledgerpipe/glue_job.py",
        "ledgerpipe/handlers/on_landing.py",
        "ledgerpipe/handlers/quality_gate.py",
        "ledgerpipe/handlers/run_report.py",
        "ledgerpipe/handlers/copy_to_bronze.py",
        "ledgerpipe/handlers/swap_silver.py",
        "ledgerpipe/handlers/common.py",
        "ledgerpipe/handlers/clients.py",
      ] : contains([for s in data.archive_file.code.source : s.filename], f)
    ])
    error_message = "The zip must hold the five handlers, their shared modules and the Glue script."
  }
}

run "log_groups_are_kept_for_the_given_days" {
  command = plan

  module {
    source = "./modules/compute"
  }

  variables {
    log_retention_days = 30
  }

  assert {
    condition = (
      toset(keys(aws_cloudwatch_log_group.lambda)) == toset(keys(aws_lambda_function.this))
      && alltrue([for k, g in aws_cloudwatch_log_group.lambda : g.name == "/aws/lambda/${aws_lambda_function.this[k].function_name}"])
    )
    error_message = "Every function has a log group with its own name. The depends_on on the log groups is checked in tests/test_terraform_static.py."
  }

  assert {
    condition = alltrue([
      for k, g in aws_cloudwatch_log_group.lambda :
      g.name == "/aws/lambda/ledgerpipe-${k}" && g.retention_in_days == 30
    ]) && length(aws_cloudwatch_log_group.lambda) == 5
    error_message = "Each function has a log group named after it, with the given retention."
  }
}
