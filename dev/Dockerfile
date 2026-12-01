ARG ERPNEXT_VERSION=v16.61.0
FROM frappe/erpnext:${ERPNEXT_VERSION}
COPY --chown=frappe:root pyproject.toml README.md apps/desk_dictation/
COPY --chown=frappe:root desk_dictation apps/desk_dictation/desk_dictation
RUN env/bin/python -m pip install --no-cache-dir --no-deps -e apps/desk_dictation \
 && ln -s /home/frappe/frappe-bench/apps/desk_dictation/desk_dictation/public assets/desk_dictation
COPY --chown=frappe:root electric_woods_field_ops/pyproject.toml electric_woods_field_ops/README.md apps/electric_woods_field_ops/
COPY --chown=frappe:root electric_woods_field_ops/electric_woods_field_ops apps/electric_woods_field_ops/electric_woods_field_ops
RUN env/bin/python -m pip install --no-cache-dir --no-deps -e apps/electric_woods_field_ops \
 && ln -s /home/frappe/frappe-bench/apps/electric_woods_field_ops/electric_woods_field_ops/public assets/electric_woods_field_ops
