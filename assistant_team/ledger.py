"""Persistent, concurrency-safe estimated resource budget for a research run.

Credits are converted only using an explicit operator-supplied proxy. Provider
latency, price changes and unknown bills mean this is not an invoice guarantee.
All processes sharing a local filesystem must use this ledger, not separate
copies. Reserve before launching work; leave ambiguous charges unmeasured.
"""
import fcntl
import json
import math
from contextlib import contextmanager
from pathlib import Path
from assistant_team.atomic import atomic_json

PROVIDERS = {'e2b','modal','adaption','codex'}


def amount(value,name):
    if type(value) not in (int,float) or not math.isfinite(value) or value < 0:
        raise ValueError(f'{name} must be finite and nonnegative')
    return float(value)


class Ledger:
    def __init__(self,path):
        self.path=Path(path)
        self.lock=self.path.with_suffix(self.path.suffix+'.lock')

    @contextmanager
    def _locked(self):
        self.path.parent.mkdir(parents=True,exist_ok=True)
        with self.lock.open('a') as stream:
            fcntl.flock(stream,fcntl.LOCK_EX)
            try: yield
            finally: fcntl.flock(stream,fcntl.LOCK_UN)

    def create(self, *, total_usd, e2b_limit_usd, modal_limit_usd, credit_usd_assumption):
        config={k:amount(v,k) for k,v in locals().copy().items() if k not in ('self',)}
        if config['total_usd']<=0 or config['credit_usd_assumption']<=0:
            raise ValueError('A positive total and credit conversion assumption are required')
        with self._locked():
            if self.path.exists(): raise ValueError('Ledger already exists')
            atomic_json(self.path,{'config':config,'operations':{},'adaption_balance_first':None,
                                   'adaption_balance_min':None})

    def _read(self): return json.loads(self.path.read_text())

    @staticmethod
    def _summary(state):
        pending={k:0.0 for k in PROVIDERS}; spent={k:0.0 for k in PROVIDERS}
        adaption_by_method={}
        for op in state['operations'].values():
            target=spent if op['status']=='settled' else pending
            target[op['provider']]+=op['amount']
            if op['provider']=='adaption' and op['status']=='settled':
                method=op.get('method','unspecified')
                adaption_by_method[method]=adaption_by_method.get(method,0.0)+op['amount']
        first=state['adaption_balance_first']; minimum=state['adaption_balance_min']
        observed=max(0,first-minimum) if first is not None and minimum is not None else 0
        # The first balance sample may be taken after earlier model calls. Add
        # their settled amount to the observed decrease, then take the maximum
        # with all recorded spend to avoid dropping pre-sample usage.
        anchored_observed=observed+state.get('adaption_spent_at_first_balance',0)
        credits=max(anchored_observed,spent['adaption'])+pending['adaption']
        total=(spent['e2b']+pending['e2b']+spent['modal']+pending['modal']+
               spent['codex']+pending['codex']+credits*state['config']['credit_usd_assumption'])
        return {'spent':spent,'reserved_or_unmeasured':pending,'adaption_observed_decrease':observed,
                'adaption_settled_credits_by_method':adaption_by_method,
                'adaption_accounted_credits':credits,'total_usd_proxy_including_reserves':total,
                'remaining_usd_proxy':state['config']['total_usd']-total}

    def view(self):
        with self._locked():
            state=self._read()
            unresolved=[name for name,op in state['operations'].items() if op['status']=='unmeasured']
            return {'config':state['config'],**self._summary(state),'unmeasured_operations':unresolved}

    def operation(self,operation_id):
        with self._locked():
            state=self._read()
            return dict(state['operations'][operation_id])

    def mark_interrupted(self, prefix):
        """Hold unfinished operations after the owning process has stopped.

        Call only during exclusive recovery, never while that owner may still
        be processing requests. A reserved operation may have been dispatched.
        """
        if not isinstance(prefix,str) or not prefix:raise ValueError('Prefix required')
        with self._locked():
            state=self._read();marked=[]
            for name,op in state['operations'].items():
                if name.startswith(prefix) and op['status']=='reserved':
                    op['status']='unmeasured';marked.append(name)
            if marked:atomic_json(self.path,state)
            return marked

    def observe_balance(self,value):
        value=amount(value,'balance')
        with self._locked():
            state=self._read()
            if state['adaption_balance_first'] is None:
                state['adaption_balance_first']=value
                state['adaption_spent_at_first_balance']=sum(
                    op['amount'] for op in state['operations'].values()
                    if op['provider']=='adaption' and op['status']=='settled')
            current=state['adaption_balance_min']
            state['adaption_balance_min']=min(current,value) if current is not None else value
            atomic_json(self.path,state)
            return self._summary(state)

    def reserve(self,operation_id,provider,value):
        value=amount(value,'reservation')
        if not isinstance(operation_id,str) or not operation_id or provider not in PROVIDERS: raise ValueError('Invalid operation')
        with self._locked():
            state=self._read()
            if operation_id in state['operations']: raise ValueError('Operation already recorded; reconcile before retry')
            if any(op['status']=='unmeasured' for op in state['operations'].values()):
                raise ValueError('Unmeasured provider cost requires reconciliation before new work')
            state['operations'][operation_id]={'provider':provider,'amount':value,'status':'reserved'}
            summary=self._summary(state); cfg=state['config']
            if summary['total_usd_proxy_including_reserves']>cfg['total_usd']:
                raise ValueError('Shared budget cannot cover reservation')
            for key in ('e2b','modal'):
                if summary['spent'][key]+summary['reserved_or_unmeasured'][key]>cfg[key+'_limit_usd']:
                    raise ValueError(f'{key} infrastructure ceiling cannot cover reservation')
            atomic_json(self.path,state)
            return summary

    def settle(self,operation_id,actual, *, method='measured_or_provider'):
        actual=amount(actual,'actual')
        if method not in ('measured_or_provider','documented_estimate','voucher_reserve','operator_reserve'):
            raise ValueError('Invalid accounting method')
        with self._locked():
            state=self._read(); op=state['operations'][operation_id]
            if op['status'] not in ('reserved','unmeasured'): raise ValueError('Operation already settled')
            op.update(status='settled',amount=actual,method=method)
            atomic_json(self.path,state)
            return self._summary(state)

    def unmeasured(self,operation_id):
        with self._locked():
            state=self._read();op=state['operations'][operation_id]
            if op['status']!='reserved': raise ValueError('Operation is not reserved')
            op['status']='unmeasured';atomic_json(self.path,state)
            return self._summary(state)
