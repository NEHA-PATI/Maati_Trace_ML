import numpy as np


def compute(recipe, arrays, layers):
    inputs=[arrays[x] for x in recipe.inputs]
    present=np.logical_and.reduce([np.isfinite(x) for x in inputs])
    qa_ok=np.ones_like(present)
    for rule in recipe.quality:
        q=arrays[rule.layer]
        finite=np.isfinite(q)
        if rule.mode=="allow_values":
            qa_ok &= finite & np.isin(q,rule.values)
        else:
            code=np.where(finite,q,0).astype(np.uint64)
            mask=sum(1<<b for b in set(rule.bits))
            qa_ok &= finite & ((code & mask)==0)
    for name, arr in zip(recipe.inputs,inputs):
        spec=layers[name]
        if spec.valid_min is not None: qa_ok &= arr>=spec.valid_min
        if spec.valid_max is not None: qa_ok &= arr<=spec.valid_max
    with np.errstate(divide="ignore",invalid="ignore"):
        if recipe.operation=="identity": out=inputs[0].copy()
        elif recipe.operation=="normalized_difference":
            den=inputs[0]+inputs[1]
            out=np.where(np.abs(den)>1e-8,(inputs[0]-inputs[1])/den,np.nan)
        elif recipe.operation=="ratio":
            out=np.where(np.abs(inputs[1])>1e-8,inputs[0]/inputs[1],np.nan)
        elif recipe.operation=="evi":
            nir,red,blue=inputs;den=nir+6*red-7.5*blue+1
            out=np.where(np.abs(den)>1e-8,2.5*(nir-red)/den,np.nan)
        elif recipe.operation=="savi":
            nir,red=inputs;den=nir+red+0.5
            out=np.where(np.abs(den)>1e-8,1.5*(nir-red)/den,np.nan)
        elif recipe.operation=="bsi":
            swir,red,nir,blue=inputs
            den=swir+red+nir+blue
            out=np.where(np.abs(den)>1e-8,(swir+red-nir-blue)/den,np.nan)
        else:
            out=np.where(inputs[0]>0,10*np.log10(inputs[0]),np.nan)
    numeric=np.isfinite(out)
    if recipe.valid_min is not None: numeric &= out>=recipe.valid_min
    if recipe.valid_max is not None: numeric &= out<=recipe.valid_max
    flags=np.zeros(present.shape,dtype=np.uint8)
    flags[~present] |= 1
    flags[present & ~qa_ok] |= 2
    flags[present & qa_ok & ~numeric] |= 4
    out[flags!=0]=np.nan
    return out,flags


def deaccumulate(values, step_hours):
    """One explicitly grouped forecast cycle; output interval amounts, not rates."""
    x=np.asarray(values,dtype=float);steps=np.asarray(step_hours)
    if len(x)!=len(steps) or len(x)==0 or np.any(steps<=0) or np.any(np.diff(steps)<=0):
        raise ValueError("ONE_ORDERED_CYCLE_REQUIRED")
    result=np.diff(x,axis=0,prepend=np.zeros_like(x[:1]))
    # Negative values are exposed, not silently clamped: evaporation can be signed.
    return result,np.diff(steps,prepend=0)


