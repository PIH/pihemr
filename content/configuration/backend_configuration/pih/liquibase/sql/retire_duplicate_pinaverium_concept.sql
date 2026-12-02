-- UHM-9674: "Pinaverium bromide and dimethicone" (bf51f828-ae1f-46eb-ad5c-e3888f27ca2b) is a server-only concept (not in OCL)
-- that duplicates PIH 21330 "Dimethicone / Pinaverium" (c095ef7e-8b4b-44c7-8b61-96445277d0be), and both have SAME-AS
-- CIEL:166369 and PIH:13290. Deletes those two mappings from the server-only concept, then retires it if nothing uses it.

delete m
  from concept_reference_map m
       inner join concept c on c.concept_id = m.concept_id and c.uuid = 'bf51f828-ae1f-46eb-ad5c-e3888f27ca2b'
       inner join concept_map_type mt on mt.concept_map_type_id = m.concept_map_type_id
           and mt.uuid = '35543629-7d8c-11e1-909d-c80aa9edcf4e'
       inner join concept_reference_term t on t.concept_reference_term_id = m.concept_reference_term_id
       inner join concept_reference_source s on s.concept_source_id = t.concept_source_id
 where (s.name = 'CIEL' and t.code = '166369')
    or (s.name = 'PIH' and t.code = '13290');

select concept_id into @duplicate_concept_id from concept where uuid = 'bf51f828-ae1f-46eb-ad5c-e3888f27ca2b';

update concept
   set retired = 1,
       retired_by = (select user_id from users where system_id = 'daemon'),
       date_retired = now(),
       retire_reason = 'UHM-9674: duplicate of Dimethicone / Pinaverium (PIH:21330)'
 where concept_id = @duplicate_concept_id
   and retired = 0
   and not exists (select 1 from obs where concept_id = @duplicate_concept_id or value_coded = @duplicate_concept_id)
   and not exists (select 1 from orders where concept_id = @duplicate_concept_id)
   and not exists (select 1 from drug where concept_id = @duplicate_concept_id)
   and not exists (select 1 from concept_answer where answer_concept = @duplicate_concept_id)
   and not exists (select 1 from concept_set where concept_id = @duplicate_concept_id);
