-- UHM-9674: when a mapping in OCL is changed in place from a reference map (e.g. SAME-AS) to CONCEPT-SET or Q-AND-A,
-- the OCL import adds the set member or answer under the mapping's uuid, but leaves the old concept_reference_map row.
-- A reference map that shares its uuid with a set member or an answer is therefore stale.

delete m
  from concept_reference_map m
       inner join concept_set cs on cs.uuid = m.uuid;

delete m
  from concept_reference_map m
       inner join concept_answer ca on ca.uuid = m.uuid;
