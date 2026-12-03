# Grafenstein bridge exit

`grafenstein_ai_abutment.npz` contains 25 reference samples on the generated Grafenstein–Sankt Andrä test route
around metre 30,228.4. The 36 m window covers the join from the asphalt deck to road terrain. The unchanged
segment between samples 11 and 12 fails the swept car-width check. A small change in heading can cross the join
with the ordinary tracking reserve and return to the reference.

`base` is the XYZ reference on the driving level and `stations` is distance along it. The owning and painted road
bands are stored per sample. Each `v_` / `f_` pair holds local KN5 vertices and indexed faces in their original
order. Faces intersecting the window's X/Z bounds plus an 18 m margin are retained for neighbouring probes.
