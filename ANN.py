import pandas as pd
from sklearn.preprocessing import StandardScaler

dataset=pd.read_csv(r"D:\chrome down\archive (6).zip",compression='zip')
input_data=dataset.iloc[:,:-1]
output_data=dataset.iloc[:,-1]
input_data = pd.get_dummies(input_data, drop_first=True)
ss = StandardScaler()
input_data = pd.DataFrame(ss.fit_transform(input_data), columns=input_data.columns)
#64374
from sklearn.model_selection import train_test_split
x_train,x_test,y_train,y_test=train_test_split(input_data,output_data,test_size=0.2,random_state=42)
import tensorflow
from keras.layers import Dense
from keras.models import Sequential


ann=Sequential()
ann.add(Dense(10,input_dim=13,activation="relu"))
ann.add(Dense(8,activation="relu"))
ann.add(Dense(6,activation="relu"))
ann.add(Dense(4,activation="relu"))
ann.add(Dense(1,activation="sigmoid"))
ann.compile(optimizer='adam',loss="binary_crossentropy",metrics=['accuracy'])
ann.fit(x_train,y_train,batch_size=800,epochs=30)

prd=ann.predict(x_test)
prd_data=[]
for i in prd:
    if i[0]>0.5:
        prd_data.append(1)
    else:
        prd_data.append(0)

pr=ann.predict(x_train)
pd_data=[]
for i in pr:
    if i[0]>0.5:
        pd_data.append(1)
    else:
        pd_data.append(0)

from sklearn.metrics import accuracy_score

l=accuracy_score(y_test,prd_data)*100
print("accuracy_score:",l)

t=accuracy_score(y_train,pd_data)*100
print("accuracy_score2:",t)

