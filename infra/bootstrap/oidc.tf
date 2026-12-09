# El proveedor OIDC de GitHub ya existía en la cuenta (es único por URL),
# así que lo leemos en vez de crearlo. Terraform no lo modifica ni lo borra.
data "aws_iam_openid_connect_provider" "github" {
  url = "https://token.actions.githubusercontent.com"
}