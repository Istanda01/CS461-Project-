"""Frozen ImageNet MobileNetV2 + trained classifier, selected on validation only."""
import argparse, copy, csv, json, os, random, time
from pathlib import Path
ROOT=Path(__file__).resolve().parent
os.environ.setdefault('TORCH_HOME',str(ROOT/'models'/'pretrained_cache'))
import torch
from torch import nn
from torch.utils.data import Dataset,DataLoader
from PIL import Image
from torchvision.models import mobilenet_v2, MobileNet_V2_Weights
from model import make_head,RoadDamageModel,image_transform,scores,CLASSES,THAI_NAMES
class Crops(Dataset):
    def __init__(self,rows,size):self.rows=rows;self.transform=image_transform(size)
    def __len__(self):return len(self.rows)
    def __getitem__(self,i):
        r=self.rows[i]
        with Image.open(ROOT/'data'/'processed'/r['path']) as im:x=self.transform(im.convert('RGB'))
        return x,r['class_id']
def main():
    ap=argparse.ArgumentParser();ap.add_argument('--size',type=int,default=224);ap.add_argument('--threads',type=int,default=4);ap.add_argument('--epochs',type=int,default=100);args=ap.parse_args()
    random.seed(461);torch.manual_seed(461);torch.set_num_threads(args.threads)
    out=ROOT/'reports';out.mkdir(exist_ok=True);(ROOT/'models').mkdir(exist_ok=True)
    manifest=json.loads((ROOT/'data'/'processed'/'manifest.json').read_text(encoding='utf-8'))
    backbone=mobilenet_v2(weights=MobileNet_V2_Weights.DEFAULT).features.eval()
    for p in backbone.parameters():p.requires_grad=False
    cache=ROOT/'models'/f'features_{args.size}.pt'
    import hashlib
    fingerprint=hashlib.sha256(json.dumps(manifest,sort_keys=True).encode()).hexdigest()
    if cache.exists():
        payload=torch.load(cache,weights_only=True)
        if payload.get('fingerprint')!=fingerprint:raise RuntimeError('Stale feature cache: remove features cache and rerun')
        features=payload['features'];print('Loaded cached embeddings',flush=True)
    else:
        features={}
        for split in ['train','val','test']:
            rows=[r for r in manifest if r['split']==split]
            loader=DataLoader(Crops(rows,args.size),batch_size=32,shuffle=False,num_workers=0)
            xx=[];yy=[];start=time.time()
            with torch.inference_mode():
                for i,(x,y) in enumerate(loader):
                    xx.append(backbone(x).mean((2,3)).clone());yy.append(y)
                    if i%10==0:print(f'Extract {split}: {min((i+1)*32,len(rows))}/{len(rows)} crops ({time.time()-start:.0f}s)',flush=True)
            features[split]=(torch.cat(xx),torch.cat(yy))
        torch.save({'features':features,'fingerprint':fingerprint},cache)
    xtrain,ytrain=features['train'];mean=xtrain.mean(0);std=xtrain.std(0).clamp(min=.1)
    features={s:((x-mean)/std,y) for s,(x,y) in features.items()}
    xtrain,ytrain=features['train'];xval,yval=features['val']
    weights=1/torch.bincount(ytrain,minlength=4).float();weights/=weights.mean()
    criterion=nn.CrossEntropyLoss(weight=weights)
    trials=[];best=None;history=[]
    for hidden,lr in [(0,.001),(0,.003),(128,.001)]:
        torch.manual_seed(461)
        head=make_head(hidden)
        opt=torch.optim.AdamW(head.parameters(),lr=lr,weight_decay=.01)
        peak=-1;patience=0;best_state=None
        for epoch in range(args.epochs):
            head.train();idx=torch.randperm(len(ytrain));total=0.
            for ix in idx.split(128):
                opt.zero_grad();loss=criterion(head(xtrain[ix]),ytrain[ix]);loss.backward();opt.step();total+=float(loss.detach())*len(ix)
            head.eval()
            with torch.inference_mode():logits=head(xval);m=scores(yval,logits.argmax(1));vl=float(criterion(logits,yval))
            history.append({'hidden':hidden,'lr':lr,'epoch':epoch+1,'train_loss':total/len(ytrain),'val_loss':vl,'val_macro_f1':m['macro_f1'],'val_accuracy':m['accuracy']})
            if m['macro_f1']>peak+1e-5:
                peak=m['macro_f1'];best_state=copy.deepcopy(head.state_dict());peak_epoch=epoch+1;patience=0
            else:patience+=1
            if epoch%10==0:print(f'head={hidden} lr={lr} epoch={epoch+1} val_f1={m["macro_f1"]:.4f} val_acc={m["accuracy"]:.4f}',flush=True)
            if patience>=15:break
        trial={'hidden':hidden,'learning_rate':lr,'best_epoch':peak_epoch,'val_macro_f1':peak};trials.append(trial)
        if best is None or peak>best['val_macro_f1']:
            best={**trial,'head_state':best_state}
    # Freeze selection BEFORE looking at held-out test results.
    model=RoadDamageModel(best['hidden']);model.features.load_state_dict(backbone.state_dict());model.head.load_state_dict(best['head_state'])
    model.feature_mean.copy_(mean);model.feature_std.copy_(std);model.eval()
    checkpoint={'state_dict':model.state_dict(),'hidden':best['hidden'],'image_size':args.size,'classes':CLASSES,'thai_names':THAI_NAMES,'architecture':'mobilenet_v2_frozen_imagenet_plus_head','seed':461,'input_scope':'cropped single road-damage region; no normal or unknown class'}
    torch.save(checkpoint,ROOT/'models'/'road_damage_mobilenet_v2.pt')
    selected_head=model.head.eval()
    xtest,ytest=features['test']
    with torch.inference_mode():probs=selected_head(xtest).softmax(1);pred=probs.argmax(1)
    test=scores(ytest,pred)
    majority=int(torch.bincount(ytrain,minlength=4).argmax());baseline=scores(ytest,torch.full_like(ytest,majority))
    report={'selected':{k:v for k,v in best.items() if k!='head_state'},'trials':trials,'test':test,'majority_baseline_test':baseline,'test_samples':len(ytest),'target_macro_f1':.5,'target_met':test['macro_f1']>=.5,'scope':checkpoint['input_scope'],'dataset_summary':json.loads((ROOT/'data'/'processed'/'dataset_summary.json').read_text(encoding='utf-8'))}
    (out/'metrics.json').write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding='utf-8')
    with (out/'training_history.csv').open('w',newline='',encoding='utf-8') as f:
        wr=csv.DictWriter(f,fieldnames=history[0].keys());wr.writeheader();wr.writerows(history)
    rows=[r for r in manifest if r['split']=='test']
    with (out/'test_predictions.csv').open('w',newline='',encoding='utf-8-sig') as f:
        wr=csv.writer(f);wr.writerow(['image','source','actual','predicted','confidence'])
        for r,p,ps in zip(rows,pred,probs):wr.writerow([r['path'],r['source_image'],r['class_code'],CLASSES[int(p)],float(ps.max())])
    lines=['# Initial model evaluation','',f'Test Macro F1: {test["macro_f1"]:.4f}',f'Test Accuracy: {test["accuracy"]:.4f}',f'Test crops: {len(ytest)}','', 'Selected using validation only: '+str(report['selected']),'','This is a cropped-region classification experiment on an India/Czech subset, not full-road detection or an official RDD benchmark. Nearby source IDs grouped before cropping; route identities not available. Confidence is uncalibrated softmax.','', '| Class | Precision | Recall | F1 | Support |','|---|---:|---:|---:|---:|']
    for cls,m in test['per_class'].items():lines.append(f'| {cls} | {m["precision"]:.3f} | {m["recall"]:.3f} | {m["f1"]:.3f} | {m["support"]} |')
    lines+=['','Confusion matrix: rows=true, columns=predicted, class order '+str(CLASSES),'',str(test['confusion_matrix']),'','Majority baseline Macro F1: '+str(baseline['macro_f1'])]
    (out/'evaluation.md').write_text('\n'.join(lines),encoding='utf-8')
    print('FINAL REPORT',json.dumps(report,ensure_ascii=False),flush=True)
if __name__=='__main__':main()


