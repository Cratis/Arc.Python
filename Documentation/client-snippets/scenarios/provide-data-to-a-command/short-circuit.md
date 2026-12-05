```python
from cratis_arc import Result, ValidationResult, command
from pydantic import BaseModel

from myapp.lending import ApplicantId, CreditBureau, CreditScore, LoanAssessment, LoanId


@command
class AssessLoan(BaseModel):
    loan_id: LoanId
    applicant: ApplicantId

    # A failure stops the command before handle() runs.
    def provide(self, bureau: CreditBureau) -> Result[CreditScore, ValidationResult]:
        score = bureau.get_score(self.applicant)
        if score is None:
            return Result.failure(ValidationResult.error("No credit history", ["applicant"]))
        return Result.success(score)

    def handle(self, credit_score: CreditScore) -> LoanAssessment:
        return LoanAssessment(self.loan_id, credit_score)
```
