"""Who may do what. Source: any active employee with a login. Processing queue: employees of the
product's processing department. Oversight / assignment of non-insurance queues: Admin."""

from apps.accounts import roles
from apps.org.models import Employee

from .models import PROCESSING_DEPARTMENT, Product


def is_admin(user) -> bool:
    return bool(user and user.is_authenticated and user.groups.filter(name=roles.ADMIN).exists())


def employee_of(user) -> Employee | None:
    if not (user and user.is_authenticated):
        return None
    return (
        Employee.objects.select_related("department")
        .filter(user_id=user.pk, is_active=True)
        .first()
    )


def processes_product(user, product: str) -> bool:
    emp = employee_of(user)
    return bool(
        emp and emp.department and emp.department.code == PROCESSING_DEPARTMENT[Product(product)]
    )


def is_department_manager(user, dept_code: str) -> bool:
    """A manager of a department: an employee of it who has direct reports in it, or (for
    Operations) the Operations Manager role."""
    emp = employee_of(user)
    if emp is None or emp.department is None or emp.department.code != dept_code:
        return False
    if dept_code == "OPS" and user.groups.filter(name=roles.OPERATIONS_MANAGER).exists():
        return True
    return Employee.objects.filter(
        reporting_manager_id=emp.pk, department_id=emp.department_id, is_active=True
    ).exists()


def is_manager_of_own_department(user) -> bool:
    emp = employee_of(user)
    if emp is None or emp.department is None:
        return False
    code = emp.department.code
    if code == "INS":
        from apps.insurance.access import is_insurance_manager

        return is_insurance_manager(user)
    return is_department_manager(user, code)


def can_assign(user, product: str) -> bool:
    """Admin always. Insurance: the Insurance Manager. Loan / SIP / Lumpsum: the manager of the
    processing department (Loan manager; Operations Manager). Department members may also CLAIM
    from the queue instead. Everyone else: no."""
    if is_admin(user):
        return True
    if product == Product.INSURANCE:
        from apps.insurance.access import is_insurance_manager

        return is_insurance_manager(user)
    return is_department_manager(user, PROCESSING_DEPARTMENT[Product(product)])


def is_processor(user, prospect) -> bool:
    """The employee the prospect is assigned to for processing (not Admin, not the source)."""
    emp = employee_of(user)
    return bool(emp and prospect.processing_employee_id == emp.pk)


def can_view_loan_clients(user) -> bool:
    return is_admin(user) or processes_product(user, Product.LOAN)


def is_loan_manager(user) -> bool:
    return is_admin(user) or is_department_manager(user, "LOAN")
