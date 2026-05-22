import numpy as np
from scipy.ndimage import gaussian_filter


def compute_connectivity(floral_array, sigma=3):
    return gaussian_filter(floral_array, sigma=sigma)


def apply_distance_decay(connectivity, decay_factor=0.5):
    return np.exp(-decay_factor * (1 - connectivity))


def compute_pollinator_score(floral, nesting, connectivity):
    w1, w2, w3 = 0.4, 0.3, 0.3
    score = (floral * w1 + nesting * w2 + connectivity * w3)
    return np.mean(score)
