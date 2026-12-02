-- UHM-9674: a retired concept keeps its SAME-AS CIEL/PIH codes, so a code that an active concept also has
-- is mapped to two concepts (e.g. CIEL:1116 on the retired legacy "ABNORMAL" and on Abnormal), and lookups by code
-- (report_mapping, concept_from_mapping) return more than one row. Deletes the SAME-AS CIEL/PIH mappings of retired
-- concepts whose code is also mapped SAME-AS to an active concept. Codes only a retired concept has are kept.

drop temporary table if exists tmp_active_same_as_terms;

create temporary table tmp_active_same_as_terms (concept_reference_term_id int primary key)
select distinct m.concept_reference_term_id
  from concept_reference_map m
       inner join concept c on c.concept_id = m.concept_id and c.retired = 0
       inner join concept_map_type mt on mt.concept_map_type_id = m.concept_map_type_id
           and mt.uuid = '35543629-7d8c-11e1-909d-c80aa9edcf4e'
       inner join concept_reference_term t on t.concept_reference_term_id = m.concept_reference_term_id
       inner join concept_reference_source s on s.concept_source_id = t.concept_source_id and s.name in ('CIEL', 'PIH');

delete m
  from concept_reference_map m
       inner join concept c on c.concept_id = m.concept_id and c.retired = 1
       inner join concept_map_type mt on mt.concept_map_type_id = m.concept_map_type_id
           and mt.uuid = '35543629-7d8c-11e1-909d-c80aa9edcf4e'
       inner join tmp_active_same_as_terms a on a.concept_reference_term_id = m.concept_reference_term_id;

drop temporary table if exists tmp_active_same_as_terms;
