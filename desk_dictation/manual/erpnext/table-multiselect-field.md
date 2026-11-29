---
title: "Table MultiSelect Field"
space: "ERPNext"
url: "https://docs.frappe.io/erpnext/table-multiselect-field"
updated: "2026-03-04"
---

The Table MultiSelect field is very similar to Link Field. The key difference is that Table MultiSelect field allows you to select multiple values.

Let us consider an example to understand the same. Let's say you want to assign a ToDo to multiple users, as shown below:

You can add a Table MultiSelect Field by using the following steps:

Step 1: Create a child DocType.
-------------------------------

Create a new DocType, enable 'Is Child Table' and 'Editable Grid' check-boxes and add a field with 'Link' type as shown below.

Set the link field as mandatory. Ensure that the field within the child table has "In List View" ticked.

Step 2: Add a field with type 'Table MultiSelect'.
--------------------------------------------------

Create a field with type 'Table MultiSelect' and add the DocType created in first step in 'options'.

You can remove any selected value by clicking on the cross sign next to selected value or by placing the cursor next to the value and pressing Backspace.

This field allows one value to be selected only once.

> Note: Table MultiSelect fields cannot be added in child DocTypes.
