"""Serialize RNG state using only primitives/tensors accepted by weights_only."""
import random
import warnings
import numpy as np
import torch

def capture_rng(device):
    name, keys, pos, gaussian, cached = np.random.get_state()
    return {
        'schema': 1,
        'python': random.getstate(),
        'numpy': (name, keys.tolist(), int(pos), int(gaussian), float(cached)),
        'torch_cpu': torch.get_rng_state(),
        'torch_cuda': torch.cuda.get_rng_state_all() if torch.device(device).type == 'cuda' else [],
    }

def restore_rng(state, device):
    if not state:
        warnings.warn('Legacy checkpoint has no RNG state; restoring weights and optimizer only.', RuntimeWarning)
        return 'legacy_seed'
    if state.get('schema') != 1:
        raise ValueError('Unsupported PPO RNG schema')
    random.setstate(state['python'])
    name, keys, pos, gaussian, cached = state['numpy']
    np.random.set_state((name, np.asarray(keys, dtype=np.uint32), pos, gaussian, cached))
    torch.set_rng_state(state['torch_cpu'].cpu())
    cuda = state['torch_cuda']
    if torch.device(device).type == 'cuda':
        if len(cuda) == torch.cuda.device_count():
            torch.cuda.set_rng_state_all([s.cpu() for s in cuda])
        else:
            warnings.warn('CUDA device count changed or CPU checkpoint; CUDA RNG is seeded anew.', RuntimeWarning)
            return 'partial_device_change'
    elif cuda:
        return 'partial_device_change'
    return 'restored'
