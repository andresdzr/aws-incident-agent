resource "aws_dynamodb_table" "diagnoses" {
  name         = "${var.project}-diagnoses"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "pk"

  attribute {
    name = "pk"
    type = "S"
  }

  ttl {
    attribute_name = "expires_at"
    enabled        = true
  }
}