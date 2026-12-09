"""Offline processing for the VOX audio effects, using the game's effect rows."""
import numpy as np

from .song import RATE


def limit(value, lower, upper):
    return np.clip(value, lower, upper)


def linearly_sample(audio, positions):
    index = np.floor(positions).astype(np.int64)
    frac = (positions - index)[:,None].astype(np.float32)
    start = audio[np.clip(index,0,len(audio)-1)]
    stop = audio[np.clip(index+1,0,len(audio)-1)]
    return start + (stop - start) * frac


def filter_audio(audio, cutoff, mode, q=.707, gain=10):
    """Apply a moving biquad response with variable cutoff between overlaps."""
    size, hop = 1024, 512
    count = (len(audio) + hop - 1) // hop + 1
    padded = np.pad(audio,((hop,count*hop-len(audio)),(0,0)))
    blocks = np.lib.stride_tricks.sliding_window_view(padded,size,axis=0)[::hop].transpose(0,2,1)
    window = np.hanning(size).astype(np.float32)
    axes = np.arange(count) * hop
    hz = np.broadcast_to(cutoff,(count,)) if np.ndim(cutoff) == 0 else cutoff[np.minimum(axes,len(audio)-1)]
    z = np.exp(-2j*np.pi*np.arange(hop+1)/size)[None,:]
    # Process in short batches to bound the spectral workspace for long holds.
    wet = np.zeros_like(padded)
    for base in range(0,count,96):
        end = min(count,base+96)
        angle = (2*np.pi/RATE * limit(hz[base:end],20,RATE*.46))[:,None]
        c = np.cos(angle)
        a = np.sin(angle)/(2*limit(q,.1,16))
        denominator = 1+a-2*c*z+(1-a)*z*z
        if mode == 'low':
            numerator = (1-c)/2 * (1+z)**2
        elif mode == 'high':
            numerator = (1+c)/2 * (1-z)**2
        elif mode == 'band':
            numerator = a * (1-z*z)
        else:
            amplitude = 10**(gain/40)
            numerator = 1+a*amplitude-2*c*z+(1-a*amplitude)*z*z
            denominator = 1+a/amplitude-2*c*z+(1-a/amplitude)*z*z
        spectrum = np.fft.rfft(blocks[base:end]*window[None,:,None],axis=1)
        response = numerator / denominator
        overlap = np.fft.irfft(spectrum*response[:,:,None],n=size,axis=1)
        overlap *= window[None,:,None]
        wet[base*hop:end*hop] += overlap[:,:hop].reshape(-1,2)
        wet[(base+1)*hop:(end+1)*hop] += overlap[:,hop:].reshape(-1,2)
    normalization = (window[:hop]**2 + window[hop:]**2)
    wet = wet[hop:hop+len(audio)]
    wet /= normalization[np.arange(len(audio))%hop,None]
    return wet


def pitch(audio, semitones):
    # Overlapping pitch-shifted grains follow the input timeline together.
    n = len(audio)
    hop = 768
    idx = np.arange(n)
    offs = idx % hop
    anchor = idx - offs
    ratio = 2 ** (limit(semitones,-24,24)/12)
    a = linearly_sample(audio,anchor + offs*ratio)
    b = linearly_sample(audio,anchor + hop + (offs-hop)*ratio)
    phase = (.5-.5*np.cos(np.pi*offs/hop))[:,None]
    return a*(1-phase) + b*phase


def blend(dry, wet, percent):
    amount = float(limit(percent/100,0,1))
    edge = min(len(dry)//2, max(1,RATE//250))
    if edge:
        ramp = np.linspace(0,amount,edge,dtype=np.float32)[:,None]
        wet[:edge] = dry[:edge]+(wet[:edge]-dry[:edge])*ramp
        wet[-edge:] = dry[-edge:]+(wet[-edge:]-dry[-edge:])*ramp[::-1]
        dry[edge:-edge] += (wet[edge:-edge]-dry[edge:-edge])*amount
        dry[:edge], dry[-edge:] = wet[:edge], wet[-edge:]
    else:
        dry += (wet-dry)*amount


def effect(audio, original, start, stop, row, bpm):
    kind, *params = row
    def param(index, default):
        return params[index] if index < len(params) else default

    dry = audio[start:stop]
    if not len(dry) or not kind:
        return
    t = np.arange(len(dry),dtype=np.int64)
    sec = t/RATE
    beat = 60/bpm
    whole = 4*beat*RATE
    wet_mix = param(0,100)
    if kind in {1,8}:
        cycle = max(1,round(whole/limit(param(0,8),.125,1024)))
        period = max(cycle, round(whole/limit(param(2,2),.125,1024)))
        wet_mix = param(1,95)
        within = t % cycle
        base = (t // period)*period
        wet = dry[np.minimum(base+within,len(dry)-1)] * limit(param(3,1),0,1.25)**((t%period)//cycle)[:,None]
        end = max(1,cycle*limit(param(4,.85),.01,1))
        fade = max(1,cycle*limit(param(5,.15),.001,1))
        wet *= limit((end+fade-within)/fade,0,1)[:,None]
    elif kind == 2:
        cycle = max(1,round(whole/limit(param(1,8),.125,1024)))
        width = cycle/limit(param(2,2),1,16)
        envelope = limit((width-(t%cycle))/max(1,RATE*.002),0,1)
        wet = dry*envelope[:,None]
    elif kind == 3:
        period = beat*limit(param(1,2),.0625,64)
        depth = (sec/period)*2*np.pi
        shift = np.pi*limit(param(3,90),0,180)/180
        wet = np.empty_like(dry)
        for channel, phase in enumerate((0,shift)):
            delay = (.0003+.0014*(1+np.sin(depth+phase)))*RATE
            history = linearly_sample(audio,start+t-delay)
            echo = linearly_sample(audio,start+t-2*delay)
            wet[:,channel] = .65*dry[:,channel]+.55*history[:,channel]+.25*limit(param(2,.5),0,1)*echo[:,channel]
    elif kind == 4:
        span = max(1,RATE*limit(param(2,.4),.01,30))
        speed = (1-limit(t/span,0,1))**limit(param(1,8)/4,.25,8)
        wet = linearly_sample(dry,np.cumsum(speed)-speed[0])
        wet *= np.minimum(1,speed*14)[:,None]
    elif kind == 5:
        period = 4*beat/limit(param(1,1),.0625,128)
        ms = (sec % period)*1000
        attack, hold, release = (limit(param(i,default),0,5000) for i,default in [(2,45),(3,50),(4,60)])
        depth = np.minimum(limit(ms/max(1,attack),0,1),limit((attack+hold+release-ms)/max(1,release),0,1))
        wet = dry*(1-depth[:,None])
    elif kind == 6:
        phase = (sec*limit(param(5,4),.0625,128)/(4*beat)) % 1
        shape = int(param(1,3))
        if shape == 1: phase = 1-phase
        elif shape == 2: phase = .5-.5*np.cos(2*np.pi*phase)
        elif shape == 3: phase = 1-np.abs(2*phase-1)
        elif shape == 4: phase = (phase>=.5).astype(np.float32)
        wet = filter_audio(dry,frequency(param(3,500),param(4,18000),phase),
                           {0:'low',1:'high',2:'band'}.get(int(param(0,0)),'low'),param(6,1.4))
        wet_mix = param(2,80)
    elif kind == 7:
        hold = int(limit(param(1,12),1,4096))
        wet = dry[t//hold*hold].copy()
    elif kind in {9,13}:
        wet = pitch(dry,param(1,12))
    elif kind == 10:
        attack = max(.01,beat*limit(param(2,1),.01,32))
        hold = max(0,beat*limit(param(3,.1),0,32))
        release = max(.01,beat*limit(param(4,1),.01,32))
        envelope = np.minimum(limit(sec/attack,0,1),limit((attack+hold+release-sec)/release,0,1))
        speed = 1-(1+limit(param(1,5)/5,.1,4))*envelope
        wet = linearly_sample(audio,start+np.cumsum(speed)-speed[0])
    elif kind in {11,12}:
        wet = filter_audio(dry,param(2,900) if kind==11 else param(1,2000),
                           'low' if kind==11 else 'high',param(3,1.4))
    elif kind == 14 and original is not None:
        mode = max(0,int(param(2,0)))
        offset = param(3,-1)
        anchor = start if offset < 0 else round(limit(offset,0,len(original)/RATE)*RATE)
        positions = anchor + (-t if mode//10%10==1 else t)
        wet = linearly_sample(original,positions)
        wet[(positions<0) | (positions>=len(original))] = 0
        center = wet.mean(axis=1,keepdims=True)
        wet = center+(wet-center)*limit(param(4,.5)*2,0,4)
        if mode//1000%10 in {1,2}:
            wet = filter_audio(wet,param(5,2000),'low' if mode//1000%10==1 else 'high',param(6,1.4))
        if mode//100%10 == 1:
            wet = wet * limit(param(0,100)/100,0,2) + dry * limit(param(1,0)/100,0,2)
            wet_mix = 100
    else:
        return
    blend(dry,wet,wet_mix)


def frequency(lo,hi,phase):
    return limit(lo,20,20000) * (limit(hi,20,20000)/limit(lo,20,20000))**limit(phase,0,1)


def laser_filter(dry, position, definition):
    position = limit(position,0,1)
    if definition and len(definition) >= 5 and definition[0] in {1,2}:
        kind, mix, lower, upper, q = definition[:5]
        cutoff = frequency(upper,lower,position) if kind == 1 else frequency(lower,upper,position)
        wet = filter_audio(dry,cutoff,'low' if kind==1 else 'high',q)
    elif definition and definition[0] == 3:
        mix = definition[1] if len(definition)>1 else 100
        hold = limit(np.round(1+position*((definition[2] if len(definition)>2 else 30)-1)),1,4096).astype(np.int64)
        frames = np.arange(len(dry))
        wet = dry[frames//hold*hold].copy()
    else:
        cutoff = frequency(350,6800,position)
        wet = filter_audio(dry,cutoff,'peak',1.1,9)
        mix = 90
    blend(dry,wet,mix)
