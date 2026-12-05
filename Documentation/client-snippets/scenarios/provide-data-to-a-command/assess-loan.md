```python
from cratis_arc import command
from pydantic import BaseModel

from myapp.lending import ApplicantId, CreditBureau, CreditScore, LoanAssessment, LoanId


@command
class AssessLoan(BaseModel):
    loan_id: LoanId
    applicant: ApplicantId

    def provide(self, bureau: CreditBureau) -> CreditScore:
        return bureau.get_score(self.applicant)

    def handle(self, credit_score: CreditScore) -> LoanAssessment:
        return LoanAssessment(self.loan_id, credit_score)
```
