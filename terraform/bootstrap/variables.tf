variable "tags" {
  type = map(string)
  default = {
    GithubRepo = "pitower"
    GithubOrg  = "swibrow"
  }
}

variable "subjects" {
  description = "The list of subjects that will be allowed to assume the role"
  type        = list(string)
  default = [
    "swibrow/home-ops:environment:production",
    # "repo:swibrow/actions-playground:*",
  ]
}

variable "plan_subjects" {
  description = "Subjects allowed to assume the read-only plan role"
  type        = list(string)
  default = [
    "swibrow/home-ops:environment:pr-plan",
  ]
}
