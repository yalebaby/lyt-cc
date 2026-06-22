"""Windows multiprocessing test"""
from multiprocessing import Pool

def square(x):
    return x * x

if __name__ == '__main__':
    with Pool(4) as p:
        result = p.map(square, range(20))
        print(f"Result: {result}")
    print("Multiprocessing OK!")
