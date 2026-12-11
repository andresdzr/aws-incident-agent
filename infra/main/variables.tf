variable "region" {
  description = "Región AWS del proyecto"
  type        = string
  default     = "eu-west-1"
}


variable "budget_email" {
  description = "Email que recibe las alertas del Budget"
  type        = string
  sensitive   = true
}

variable "project" {
  description = "Prefijo para los nombres de todos los recursos"
  type        = string
  default     = "incident-agent"
}

variable "bedrock_model_id" {
  description = "Perfil de inferencia de Bedrock que usa el agente"
  type        = string
  default     = "eu.amazon.nova-2-lite-v1:0"
}