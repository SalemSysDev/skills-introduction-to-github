"""كتالوج الصلاحيات والأدوار الافتراضية.

كل صلاحية لها رمز فريد يُستخدم في الكود عبر ``@permission_required``.
يمكن للمدير تعديل صلاحيات أي دور من شاشة «الأدوار والصلاحيات».
"""

PERMISSIONS = [
    # (code, الاسم, المجموعة)
    ("dashboard.admin", "لوحة تحكم المدير الشاملة", "لوحات التحكم"),
    ("dashboard.manager", "لوحة تحكم مشرف المبيعات", "لوحات التحكم"),

    ("sales.create", "تنفيذ عمليات البيع", "المبيعات"),
    ("sales.view_own", "عرض مبيعاته الخاصة", "المبيعات"),
    ("sales.view_all", "عرض جميع المبيعات", "المبيعات"),
    ("sales.edit", "تعديل الفواتير", "المبيعات"),
    ("sales.cancel", "إلغاء الفواتير", "المبيعات"),
    ("sales.discount_unlimited", "منح خصم يتجاوز الحد المسموح", "المبيعات"),
    ("sales.credit", "البيع الآجل", "المبيعات"),

    ("customers.view", "عرض العملاء", "العملاء"),
    ("customers.manage", "إضافة وتعديل العملاء", "العملاء"),
    ("customers.collect", "تحصيل مبالغ آجلة", "العملاء"),

    ("products.view", "عرض المنتجات", "المخزون"),
    ("products.manage", "إدارة المنتجات والتصنيفات", "المخزون"),
    ("inventory.adjust", "إدخال وإخراج وتسوية المخزون", "المخزون"),
    ("inventory.view_movements", "عرض حركة المخزون", "المخزون"),

    ("employees.view", "عرض بيانات الموظفين", "الموظفون"),
    ("employees.manage", "إضافة وتعديل الموظفين", "الموظفون"),

    ("attendance.self", "تسجيل حضوره وانصرافه", "الحضور"),
    ("attendance.view", "عرض سجلات الحضور", "الحضور"),
    ("attendance.manage", "تعديل سجلات الحضور", "الحضور"),

    ("payroll.view_own", "عرض راتبه وكشف حسابه", "الرواتب"),
    ("payroll.view", "عرض رواتب الموظفين", "الرواتب"),
    ("payroll.manage", "إعداد واعتماد الرواتب", "الرواتب"),
    ("payroll.pay", "صرف الرواتب", "الرواتب"),
    ("payroll.adjustments", "إدارة المكافآت والخصومات والسلف", "الرواتب"),

    ("cash.operate", "فتح وإغلاق ورديته", "الصندوق"),
    ("cash.view_all", "متابعة جميع الصناديق والورديات", "الصندوق"),
    ("cash.manage", "إدارة الصناديق والسحب والإيداع", "الصندوق"),

    ("expenses.view", "عرض المصروفات", "المصروفات"),
    ("expenses.manage", "تسجيل وإلغاء المصروفات", "المصروفات"),

    ("reports.sales", "تقارير المبيعات", "التقارير"),
    ("reports.financial", "التقارير المالية", "التقارير"),
    ("reports.hr", "تقارير الموظفين والرواتب", "التقارير"),
    ("reports.inventory", "تقارير المخزون", "التقارير"),
    ("reports.cash", "تقارير الصندوق", "التقارير"),

    ("users.manage", "إدارة المستخدمين", "النظام"),
    ("roles.manage", "إدارة الأدوار والصلاحيات", "النظام"),
    ("settings.manage", "إعدادات النظام", "النظام"),
    ("audit.view", "عرض سجل التدقيق", "النظام"),
]

PERMISSION_CODES = {p[0] for p in PERMISSIONS}

ROLE_SUPER_ADMIN = "super_admin"
ROLE_SALES_MANAGER = "sales_manager"
ROLE_EMPLOYEE = "employee"

DEFAULT_ROLES = {
    ROLE_SUPER_ADMIN: {
        "name": "مدير النظام",
        "description": "وصول كامل لجميع أجزاء النظام",
        "is_super": True,
        "permissions": sorted(PERMISSION_CODES),
    },
    ROLE_SALES_MANAGER: {
        "name": "مشرف المبيعات",
        "description": "متابعة المبيعات والموظفين وتقارير المبيعات",
        "is_super": False,
        "permissions": [
            "dashboard.manager",
            "sales.create", "sales.view_own", "sales.view_all", "sales.edit",
            "sales.cancel", "sales.discount_unlimited", "sales.credit",
            "customers.view", "customers.manage", "customers.collect",
            "products.view", "inventory.view_movements",
            "employees.view", "attendance.self", "attendance.view",
            "payroll.view_own",
            "cash.operate",
            "expenses.view",
            "reports.sales", "reports.inventory",
        ],
    },
    ROLE_EMPLOYEE: {
        "name": "موظف / كاشير",
        "description": "تنفيذ المبيعات وتسجيل الحضور",
        "is_super": False,
        "permissions": [
            "sales.create", "sales.view_own", "sales.credit",
            "customers.view",
            "products.view",
            "attendance.self",
            "payroll.view_own",
            "cash.operate",
        ],
    },
}
