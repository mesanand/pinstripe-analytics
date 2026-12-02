{#- Generic test: rows where the boolean expression is false (or null) fail. -#}
{% test expression_is_true(model, expression, column_name=none, where=none) %}

select *
from {{ model }}
where not coalesce(({{ expression }}), false)
{%- if where is not none %}
  and ({{ where }})
{%- endif %}

{% endtest %}
