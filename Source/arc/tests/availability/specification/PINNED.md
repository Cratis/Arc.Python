Pinned copies of `Specifications/availability` of Cratis/Arc (manifest format version 1): `README.md`,
`manifest.schema.json` and `vectors/gates.json`, copied byte for byte from Cratis/Arc commit
`c45c3b3daec47f5ebbc20eeaaa6f2de7a0e6e9da` (the local checkout is shallow; the folder was last changed in its
history at `9454115dd38fcf4be7479f8b7fa3eeccd572f344`). They are identical to the copies Arc for Elixir pins from
`main` at the merge of Cratis/Arc pull request #3991, which added the manifest, its schema and the vectors in pull
request #3990.

Never edit a pinned copy to make an implementation pass: change the contract in Cratis/Arc first, then copy it again.
