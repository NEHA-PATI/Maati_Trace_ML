# Acquisition terminal and admin flow

The boundary directory is configured by `MAATI_ACQ_BOUNDARIES` and defaults to
`./data/boundaries`. Files must be named `<district>_boundary.geojson` and use
EPSG:4326 coordinates. The service hashes the boundary file and stores that
hash as `boundary_version` in each job request.

The admin UI should:

1. `GET /v1/historical-acquisition/boundaries`
2. Let an admin select a district.
3. `GET /v1/historical-acquisition/boundaries/{district}`
4. Display the resolved bbox and boundary version.
5. `GET /v1/historical-acquisition/sources`
6. Let the admin select sources and `catalog_only` or `archive`.
7. `POST /v1/historical-acquisition/plan` with `district`, dates, sources,
   stage, mode, and storage URI.
8. Display the returned normalized request and shard counts.
9. After confirmation, `POST /v1/historical-acquisition/jobs` with the same
   request.
10. Poll the job and shard endpoints until a terminal state.

The UI must not ask users to type adapters, provider URLs, bounding boxes, or
boundary hashes. Those values come from the registry, manifest, and boundary
resolver.
