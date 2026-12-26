#!/bin/sh
set -eu
cd "$(dirname "$0")"
g++ -O2 -std=c++11 -I vendor reader.cpp vendor/MLX90640_API.cpp -o reader.new
mv reader.new reader
echo 'Built native MLX90640 reader. No sensor access performed.'
