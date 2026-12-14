# Roles, warehouse and schemas for the de-identification platform (Snowflake-Labs/snowflake provider 1.x).
# Column tags, masking and row access policies are generated from the catalog: `deid governance-sql`.

terraform {
  required_version = ">= 1.6"
  required_providers {
    snowflake = {
      source  = "Snowflake-Labs/snowflake"
      version = "~> 1.0"
    }
  }
}

provider "snowflake" {
  # account, user and private key come from SNOWFLAKE_* environment variables in CI
  role = "SECURITYADMIN"
}

variable "database" {
  type    = string
  default = "CLINICAL"
}

variable "studies" {
  description = "Approved studies: one read-only role each, granted to the recipient team's role"
  type        = map(object({ grantee_role = string }))
  default     = {}
}

resource "snowflake_account_role" "phi_admin" {
  name    = "PHI_ADMIN"
  comment = "Break-glass: unmasked PHI. Membership reviewed monthly."
}

resource "snowflake_account_role" "deid_engineer" {
  name    = "DEID_ENGINEER"
  comment = "Builds research extracts: identifiers masked, dates truncated to year."
}

resource "snowflake_account_role" "study" {
  for_each = var.studies
  name     = "STUDY_${upper(replace(each.key, "-", "_"))}"
  comment  = "Read-only access to the research views for ${each.key}; rows limited by the study_cohort policy"
}

resource "snowflake_grant_account_role" "study_to_team" {
  for_each         = var.studies
  role_name        = snowflake_account_role.study[each.key].name
  parent_role_name = each.value.grantee_role
}

resource "snowflake_warehouse" "deid" {
  name           = "DEID_WH"
  warehouse_size = "XSMALL"
  auto_suspend   = 60
  auto_resume    = true
}

resource "snowflake_schema" "research" {
  database = var.database
  name     = "RESEARCH"
  comment  = "Per-study secure views; never base tables"
}

resource "snowflake_grant_privileges_to_account_role" "deid_usage_wh" {
  account_role_name = snowflake_account_role.deid_engineer.name
  privileges        = ["USAGE"]
  on_account_object {
    object_type = "WAREHOUSE"
    object_name = snowflake_warehouse.deid.name
  }
}

resource "snowflake_grant_privileges_to_account_role" "deid_read_ehr" {
  account_role_name = snowflake_account_role.deid_engineer.name
  privileges        = ["SELECT"]
  on_schema_object {
    all {
      object_type_plural = "TABLES"
      in_schema          = "\"${var.database}\".\"EHR\""
    }
  }
}

resource "snowflake_grant_privileges_to_account_role" "study_read_research" {
  for_each          = var.studies
  account_role_name = snowflake_account_role.study[each.key].name
  privileges        = ["SELECT"]
  on_schema_object {
    future {
      object_type_plural = "VIEWS"
      in_schema          = "\"${var.database}\".\"${snowflake_schema.research.name}\""
    }
  }
}
