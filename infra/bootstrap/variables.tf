variable "region" {
  description = "Región AWS del proyecto"
  type        = string
  default     = "eu-west-1"
}

variable "project" {
  description = "Prefijo de nombres de recursos"
  type        = string
  default     = "incident-agent"
}

variable "github_owner" {
  description = "Usuario de GitHub dueño del repo"
  type        = string
  default     = "andresdzr"
}

variable "github_repo" {
  description = "Nombre del repo"
  type        = string
  default     = "aws-incident-agent"
}