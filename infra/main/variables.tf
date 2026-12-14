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

variable "eval_model_ids" {
  description = "Perfiles de inferencia extra que el diagnoser puede usar en la evaluación"
  type        = list(string)
  default     = ["eu.amazon.nova-micro-v1:0", "eu.amazon.nova-pro-v1:0"]
}

variable "agent_version" {
  description = "v1 = evidencias fijas, v2 = agente con herramientas"
  type        = string
  default     = "v2"

  validation {
    condition     = contains(["v1", "v2"], var.agent_version)
    error_message = "agent_version debe ser v1 o v2."
  }
}

variable "public_demo_daily_quota" {
  description = "Demos públicas permitidas al día (UTC)"
  type        = number
  default     = 10
}

variable "public_demo_allowed_origins" {
  description = "Orígenes que pueden llamar al API de la demo pública (CORS)"
  type        = list(string)
  default     = ["https://andres-diaz.com", "https://www.andres-diaz.com"]
}