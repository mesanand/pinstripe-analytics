{#-
  Use the configured custom schema verbatim (staging, intermediate, marts, ...)
  instead of dbt's default "<target_schema>_<custom_schema>" concatenation.
  Python code reads marts by fixed names, so schema names must be stable.
-#}
{% macro generate_schema_name(custom_schema_name, node) -%}
    {%- if custom_schema_name is none -%}
        {{ target.schema }}
    {%- else -%}
        {{ custom_schema_name | trim }}
    {%- endif -%}
{%- endmacro %}
