# Almacén vectorial de los runbooks (fase 6).
# El texto de cada trozo se guarda en los metadatos del vector,
# así que no hace falta un bucket S3 aparte: git es la fuente de verdad.

resource "aws_s3vectors_vector_bucket" "runbooks" {
  vector_bucket_name = "incident-agent-runbooks"
  force_destroy      = true
}

resource "aws_s3vectors_index" "runbooks" {
  vector_bucket_name = aws_s3vectors_vector_bucket.runbooks.vector_bucket_name
  index_name         = "runbooks"
  data_type          = "float32"
  dimension          = 1024
  distance_metric    = "cosine"

  metadata_configuration {
    non_filterable_metadata_keys = ["texto"]
  }
}

output "runbooks_vector_bucket" {
  value = aws_s3vectors_vector_bucket.runbooks.vector_bucket_name
}

output "runbooks_index_arn" {
  value = aws_s3vectors_index.runbooks.index_arn
}