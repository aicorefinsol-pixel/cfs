from apps.accounts import roles

# Defined on InvestmentProduct (models.py), granted to the Admin group only (accounts 0021). The
# permission alone never authorizes management: access.can_manage_products also requires Admin
# group membership and refuses a Boss holder (which always also holds Admin), and the database
# guard (portfolio_changes 0002 / 0003) applies the same rules to the named actor.
MANAGE_PRODUCTS = roles.PERM_MANAGE_PRODUCTS
