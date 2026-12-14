-- Who read a PHI-tagged column in the last 30 days, through which role and query.
-- ACCESS_HISTORY records base-object column access even through views.
WITH phi_columns AS (
    SELECT object_database, object_schema, object_name, column_name, tag_value
    FROM snowflake.account_usage.tag_references
    WHERE tag_name = 'PHI_CLASS' AND domain = 'COLUMN' AND tag_value <> 'clinical'
),
reads AS (
    SELECT ah.query_id, ah.user_name, ah.query_start_time,
           obj.value:"objectName"::string AS object_name,
           col.value:"columnName"::string AS column_name
    FROM snowflake.account_usage.access_history ah,
         LATERAL FLATTEN(input => ah.base_objects_accessed) obj,
         LATERAL FLATTEN(input => obj.value:"columns") col
    WHERE ah.query_start_time >= DATEADD('day', -30, CURRENT_TIMESTAMP())
)
SELECT r.user_name, q.role_name, p.tag_value AS phi_class, r.object_name, r.column_name,
       count(*) AS reads, max(r.query_start_time) AS last_read
FROM reads r
JOIN phi_columns p
  ON r.object_name = p.object_database || '.' || p.object_schema || '.' || p.object_name
 AND r.column_name = p.column_name
JOIN snowflake.account_usage.query_history q ON q.query_id = r.query_id
GROUP BY 1, 2, 3, 4, 5
ORDER BY reads DESC;
