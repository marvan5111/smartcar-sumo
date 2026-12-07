#!/usr/bin/env bash
# Builds the road network and traffic routes. Run once: bash setup_sumo.sh
# Needs SUMO installed and SUMO_HOME set (e.g. export SUMO_HOME=/usr/share/sumo)
set -e
mkdir -p sumo data

# 6x6 grid city, 200 m blocks, traffic lights at junctions
netgenerate --grid --grid.number=6 --grid.length=200 \
  --default.lanenumber 1 --tls.guess true \
  -o sumo/grid.net.xml

# Normal traffic: 1 car every ~2 s for 1800 s
python3 "$SUMO_HOME/tools/randomTrips.py" -n sumo/grid.net.xml \
  -r sumo/city.rou.xml -e 1800 -p 2 --validate \
  --trip-attributes='departLane="best" departSpeed="max"' --seed 42

# Heavy traffic: 1 car every ~0.7 s
python3 "$SUMO_HOME/tools/randomTrips.py" -n sumo/grid.net.xml \
  -r sumo/heavy.rou.xml -e 1800 -p 0.7 --validate \
  --trip-attributes='departLane="best" departSpeed="max"' --seed 7

echo "Done. Next: python collect_data.py --scenario city"
