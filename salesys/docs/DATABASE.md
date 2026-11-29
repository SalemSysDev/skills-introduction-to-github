# تصميم قاعدة البيانات

26 جدولاً على InnoDB بترميز `utf8mb4`. جميع المبالغ `DECIMAL(14,2)`. المخطط الكامل في [`database/schema.sql`](../database/schema.sql).

## مخطط العلاقات (ERD)

```mermaid
erDiagram
    roles ||--o{ users : "role_id"
    roles }o--o{ permissions : role_permissions
    employees |o--o| users : "employee_id"
    categories ||--o{ products : "category_id"
    products ||--o{ stock_movements : ""
    products ||--o{ sale_items : ""
    customers ||--o{ sales : ""
    users ||--o{ sales : "البائع user_id"
    employees ||--o{ sales : "employee_id"
    shifts ||--o{ sales : "shift_id"
    sales ||--o{ sale_items : ""
    sales ||--o{ customer_payments : ""
    sales |o--o| sales : "replaces_id"
    cash_registers ||--o{ shifts : ""
    users ||--o{ shifts : "المسؤول user_id"
    shifts ||--o{ cash_transactions : ""
    cash_transactions |o--o| cash_transactions : "reversal_of_id"
    shifts ||--o{ expenses : ""
    employees ||--o{ attendance : ""
    attendance ||--o{ attendance_history : ""
    employees ||--o{ salaries : ""
    salaries ||--o{ salary_payments : ""
    employees ||--o{ bonuses : ""
    employees ||--o{ salary_deductions : ""
    employees ||--o{ advances : ""
    advances ||--o{ advance_repayments : ""
    salaries ||--o{ advance_repayments : ""
    salaries |o--o{ bonuses : "salary_id"
    salaries |o--o{ salary_deductions : "salary_id"
    users ||--o{ audit_logs : ""
```

## الجداول

| الجدول | الغرض | قيود مهمة |
|---|---|---|
| `users` | حسابات الدخول | `username` فريد، `employee_id` فريد، قفل مؤقت بعد 5 محاولات |
| `roles` / `permissions` / `role_permissions` | الأدوار والصلاحيات | `code` فريد |
| `employees` | ملفات الموظفين | `emp_no` فريد، `basic_salary >= 0` |
| `categories` / `products` | المنتجات | `sku` و`barcode` فريدان، الأسعار ≥ 0 |
| `stock_movements` | كل تغيير في الكمية مع الرصيد بعده | مرجع للمستند المسبب |
| `customers` | العملاء وحد الائتمان | |
| `sales` | رأس الفاتورة ولقطة المجاميع | `invoice_no` و`request_token` فريدان، `total/paid/due >= 0` |
| `sale_items` | البنود مع لقطة الاسم والسعر والتكلفة | `quantity > 0` |
| `customer_payments` | تحصيلات الآجل | `amount > 0`، `request_token` فريد |
| `cash_registers` | الصناديق | `name` فريد |
| `shifts` | الورديات ولقطة الإغلاق (متوقع/فعلي/عجز/فائض) | `open_lock` فريد = وردية مفتوحة واحدة لكل صندوق |
| `cash_transactions` | دفتر الصندوق (لا يُعدّل ولا يُحذف) | `amount > 0`، `direction IN ('in','out')`، `reversal_of_id` فريد (لا يُعكس القيد مرتين) |
| `expenses` | المصروفات | إلغاء بقيد عكسي فقط |
| `attendance` | سجل يومي | `UNIQUE(employee_id, work_date)` |
| `attendance_history` | تعديلات الحضور (قبل/بعد/السبب/المعدّل) | |
| `salaries` | كشف الراتب الشهري ولقطة كل مكوناته | `UNIQUE(employee_id, year, month)` |
| `bonuses` / `salary_deductions` | بنود متغيرة مرتبطة بالكشف | `amount > 0` |
| `advances` / `advance_repayments` | السلف وأقساطها لكل كشف | `repaid_amount <= amount`، `UNIQUE(advance_id, salary_id)` |
| `salary_payments` | دفعات صرف الراتب | `amount > 0`، `request_token` فريد |
| `audit_logs` | سجل التدقيق (المستخدم، العملية، التفاصيل JSON، IP، الوقت) | |
| `system_settings` | الإعدادات القابلة للتعديل | |

## سياسة الحذف
- السجلات المالية (`sales`, `cash_transactions`, `expenses`, `salary_payments`, `customer_payments`, `advances`) لا تُحذف: الإلغاء يغيّر الحالة ويسجّل قيداً عكسياً.
- المنتج المرتبط بمبيعات يُوقف (`is_active=0`) بدلاً من حذفه.
- المفاتيح الأجنبية على السجلات المالية `RESTRICT` لمنع الحذف المتسلسل غير المقصود.
