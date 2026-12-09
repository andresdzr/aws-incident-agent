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

variable "budget_email" {
  description = "Email que recibe las alertas del Budget"
  type        = string
  sensitive   = true
}