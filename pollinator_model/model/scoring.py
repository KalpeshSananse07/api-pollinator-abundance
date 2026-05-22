import numpy as np
import pandas as pd


def load_biophysical_table(csv_path):
    df = pd.read_csv(csv_path)
    lookup = {}
    for _, row in df.iterrows():
        lucode = int(row["lucode"])
        floral = (row["floral_resources_spring_index"] + row["floral_resources_summer_index"]) / 2
        nesting = (row["nesting_cavity_availability_index"] + row["nesting_ground_availability_index"]) / 2
        lookup[lucode] = {"floral": float(floral), "nesting": float(nesting)}
    return lookup


def map_lulc_to_scores(lulc_array, biophysical_table_path):
    lookup = load_biophysical_table(biophysical_table_path)
    floral = np.zeros_like(lulc_array, dtype=float)
    nesting = np.zeros_like(lulc_array, dtype=float)

    for lulc_value, scores in lookup.items():
        pixel_mask = lulc_array == lulc_value
        floral[pixel_mask] = scores["floral"]
        nesting[pixel_mask] = scores["nesting"]

    return floral, nesting
