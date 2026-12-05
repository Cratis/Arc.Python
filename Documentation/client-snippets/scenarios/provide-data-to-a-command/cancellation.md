```python
from cratis_arc import command
from pydantic import BaseModel

from myapp.lending import ApplicantId, CreditBureau, CreditScore, LoanAssessment, LoanId


@command
class AssessLoan(BaseModel):
    loan_id: LoanId
    applicant: ApplicantId

    # There is no cancellation token to pass: provide and handle run as asyncio coroutines, and a
    # cancelled operation raises asyncio.CancelledError at the await it is waiting on.
    async def provide(self, bureau: CreditBureau) -> CreditScore:
        return await bureau.fetch_score(self.applicant)

    async def handle(self, credit_score: CreditScore) -> LoanAssessment:
        return LoanAssessment(self.loan_id, credit_score)
```
