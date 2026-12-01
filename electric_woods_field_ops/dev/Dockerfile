FROM desk-dictation-dev
COPY --chown=frappe:root desk_dictation apps/desk_dictation/desk_dictation
COPY --chown=frappe:root electric_woods_field_ops apps/electric_woods_field_ops
RUN env/bin/python -m pip install --no-deps -e apps/electric_woods_field_ops \
 && ln -sfn /home/frappe/frappe-bench/apps/electric_woods_field_ops/electric_woods_field_ops/public assets/electric_woods_field_ops
