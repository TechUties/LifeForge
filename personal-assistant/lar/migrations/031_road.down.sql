DROP TABLE IF EXISTS lar.road_proposals;
DROP TABLE IF EXISTS lar.road_not_taken;
REVOKE DELETE ON lar.shred_keys FROM lar_app, lar_worker;
