```python
from myapp.lending import ApplicantId, CreditScore, LoanAssessment, LoanId
from myapp.lending.assess_loan import AssessLoan


def test_should_return_the_assessment() -> None:
    command = AssessLoan(loan_id=LoanId.new(), applicant=ApplicantId.new())

    assert isinstance(command.handle(CreditScore(800)), LoanAssessment)
```
