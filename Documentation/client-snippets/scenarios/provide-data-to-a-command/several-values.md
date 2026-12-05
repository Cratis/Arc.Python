```python
from cratis_arc import command
from pydantic import BaseModel

from myapp.lending import ApplicantId, CreditBureau, CreditScore, LoanAssessment, LoanId, RiskBand, RiskModel


@command
class AssessLoan(BaseModel):
    loan_id: LoanId
    applicant: ApplicantId

    # Each value of the tuple is handed to handle() by its type.
    def provide(self, bureau: CreditBureau, risk: RiskModel) -> tuple[CreditScore, RiskBand]:
        return bureau.get_score(self.applicant), risk.band(self.applicant)

    def handle(self, score: CreditScore, band: RiskBand) -> LoanAssessment:
        return LoanAssessment(self.loan_id, score, band)
```
