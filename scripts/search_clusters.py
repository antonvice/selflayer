"""Centroids shared by Selflayer's file and memory indexes."""


def e_means(vectors, groups):
    import numpy as np

    if groups == 1:
        center = vectors.mean(axis=0, keepdims=True)
        return center / max(float(np.linalg.norm(center)), 1e-12)
    from faiss.contrib.e_means import NumpyEmeans

    trainer = NumpyEmeans(
        vectors.shape[1], groups, nepochs=3, spherical=True, capture_assignments=False
    )
    centers, _ = trainer.train(vectors)
    return np.ascontiguousarray(centers, dtype=np.float32)
